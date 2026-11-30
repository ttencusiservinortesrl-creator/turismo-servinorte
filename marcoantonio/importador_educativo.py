"""Importa la planilla "PL - MAT EDUCATIVO SERVICIOS 2026" al rubro Educativo.

- SERVICIOS CONTRATADOS: una salida por renglón (vehículo), con tarifa neta × cantidad, en Educativo (todo facturado).
- VIAJES ESPECIALES: van al rubro Especiales (todo sin factura), con la tarifa neta. Al volver a importar se
  reemplazan solo esas salidas (las marcadas "Planilla educativo"), no lo que se cargue a mano en Especiales.
- CUENTA CORRIENTE: pagos (PAGO / RECIBO) y facturas. Se aplican a los meses de la más vieja a la más nueva.
- Los meses con viajes quedan cerrados al último día del mes, así el saldo coincide con la hoja LIQUIDACIÓN.
- La hoja "SERVICIOS CONTRATADOS RESPALDO" no se usa (es una copia vieja).
Reemplaza lo del rubro Educativo y los viajes especiales que vinieron de esta planilla.
"""
import calendar
from decimal import Decimal

from django.db import transaction

from .importador import ErrorImportacion, _dec, _fecha, _texto
from .models import (EDUCATIVO, ESPECIALES, FACTURADA, FACTURADO_POR_RUBRO, Comprobante, EntregaInsumo, ImputacionComprobante,
                     ImputacionPago, Liquidacion, Pago, ServicioMAT, forzar_efectivo, pesos_texto, redondear)

HOJAS = ('SERVICIOS CONTRATADOS', 'CUENTA CORRIENTE')
MARCA = 'Planilla educativo'  # en las observaciones de los viajes especiales importados
MEDIOS = {'TRANSFERENCIA': 'transferencia', 'EFECTIVO': 'efectivo', 'CHEQUE': 'cheque'}


def es_planilla_educativo(wb):
    return all(h in wb.sheetnames for h in HOJAS)


def _salidas(ws, especial):
    """Renglones desde la fila 3 hasta TOTALES. Columnas: N° SVC, MES, FECHA, ITINERARIO, DURACIÓN, VEHÍCULO, CANT.,
    TARIFA NETA (por unidad), ... OBSERVACIONES (K en servicios, L en especiales)."""
    filas = []
    for fila in ws.iter_rows(min_row=3, values_only=True):
        if _texto(fila[0]).upper().startswith('TOTAL'):
            break
        fecha, neto = _fecha(fila[2]), _dec(fila[7])
        if not fecha or neto is None:
            continue
        cantidad = int(_dec(fila[6], Decimal(1)))
        obs = _texto(fila[11] if especial and len(fila) > 11 else fila[10] if len(fila) > 10 else '')
        filas.append({'svc': _texto(fila[0]), 'fecha': fecha, 'itinerario': _texto(fila[3]), 'duracion': _texto(fila[4]),
                      'vehiculo': _texto(fila[5]), 'cantidad': cantidad, 'neto': redondear(neto * cantidad),
                      'obs': obs, 'especial': especial})
    return filas


def _repartir(importe, liquidaciones, disponible, crear):
    """Aplica `importe` a las liquidaciones en orden, hasta lo que falta de cada una. Devuelve lo que sobró."""
    for liq in liquidaciones:
        if importe <= 0:
            break
        tomado = min(importe, disponible[liq.pk])
        if tomado > 0:
            crear(liq, tomado)
            disponible[liq.pk] -= tomado
            importe -= tomado
    return importe


@transaction.atomic
def importar(wb):
    if not es_planilla_educativo(wb):
        raise ErrorImportacion('No es la planilla de Educativo (faltan las hojas SERVICIOS CONTRATADOS y CUENTA CORRIENTE).')
    avisos = []

    # Se borra lo anterior de Educativo
    ImputacionPago.objects.filter(liquidacion__rubro=EDUCATIVO).delete()
    ImputacionComprobante.objects.filter(liquidacion__rubro=EDUCATIVO).delete()
    Pago.objects.filter(rubro=EDUCATIVO).delete()
    Comprobante.objects.filter(rubro=EDUCATIVO).delete()
    EntregaInsumo.objects.filter(liquidacion__rubro=EDUCATIVO).delete()
    ServicioMAT.objects.filter(liquidacion__rubro=EDUCATIVO).delete()
    Liquidacion.objects.filter(rubro=EDUCATIVO).delete()
    # Viajes especiales que vinieron de esta planilla (y los meses de Especiales que queden vacíos)
    ServicioMAT.objects.filter(liquidacion__rubro=ESPECIALES, observaciones__startswith=MARCA).delete()
    for liq in Liquidacion.objects.filter(rubro=ESPECIALES):
        if not (liq.servicios.exists() or liq.entregas.exists() or liq.imputaciones_pagos.exists()
                or liq.imputaciones_comprobantes.exists()):
            liq.delete()

    filas = _salidas(wb['SERVICIOS CONTRATADOS'], False)
    if 'VIAJES ESPECIALES' in wb.sheetnames:
        filas += _salidas(wb['VIAJES ESPECIALES'], True)
    if not filas:
        raise ErrorImportacion('No encontré viajes en la hoja SERVICIOS CONTRATADOS.')

    liquidaciones = {}
    for f in sorted(filas, key=lambda f: (f['fecha'], f['svc'])):
        rubro = ESPECIALES if f['especial'] else EDUCATIVO
        periodo = f['fecha'].replace(day=1)
        if (rubro, periodo) not in liquidaciones:
            liq = Liquidacion.objects.filter(rubro=rubro, periodo=periodo).first()
            if not liq:
                ultimo = periodo.replace(day=calendar.monthrange(periodo.year, periodo.month)[1])
                liq = Liquidacion.objects.create(
                    rubro=rubro, periodo=periodo, fecha_cierre=ultimo,
                    porcentaje_facturado=FACTURADO_POR_RUBRO[rubro], porcentaje_iva=Decimal('10.5'))
            liquidaciones[(rubro, periodo)] = liq
        partes = ([MARCA] if f['especial'] else []) + [f'SVC {f["svc"]}', f['duracion'], f['obs']]
        ServicioMAT.objects.create(
            liquidacion=liquidaciones[(rubro, periodo)], fecha=f['fecha'],
            unidad=f'{f["cantidad"]} × {f["vehiculo"]}'[:60], servicio=f['itinerario'][:200], tarifa_elegida='otra',
            tarifa_otra=f['neto'], observaciones=' · '.join(p for p in partes if p)[:200])
    # Los pagos y facturas de la cuenta corriente son de los servicios contratados (Educativo)
    meses = sorted((l for (r, _), l in liquidaciones.items() if r == EDUCATIVO), key=lambda l: l.periodo)
    especiales = [f for f in filas if f['especial']]

    # Cuenta corriente: pagos y facturas (columnas: fecha, svc/ref, concepto, tipo movimiento, tipo comprobante,
    # n° comprobante, medio, iva ref., importe, debe, haber, ..., observaciones, cuenta)
    pagos, facturas = [], []
    for fila in wb['CUENTA CORRIENTE'].iter_rows(min_row=3, values_only=True):
        fecha, importe = _fecha(fila[0]), _dec(fila[8])
        if not fecha or not importe:
            continue
        movimiento = _texto(fila[3]).upper()
        obs = ' · '.join(p for p in (_texto(fila[1]), _texto(fila[2]), _texto(fila[13] if len(fila) > 13 else ''),
                                     _texto(fila[14] if len(fila) > 14 else '')) if p)
        if 'PAGO' in movimiento or 'RECIBO' in movimiento:
            tipo = _texto(fila[4]).upper()
            pagos.append(Pago.objects.create(
                rubro=EDUCATIVO, fecha=fecha, medio=MEDIOS.get(_texto(fila[6]).upper(), 'otro'), importe_origen=importe,
                tipo_recibo=tipo if tipo in ('REC A', 'REC M') else '', numero_recibo=_texto(fila[5])[:40],
                observaciones=obs[:200]))
        elif 'FACTURA' in movimiento or 'NOTA' in movimiento:
            tipo = _texto(fila[4]).upper() or 'FAC A'
            facturas.append(Comprobante.objects.create(
                rubro=EDUCATIVO, fecha=fecha, tipo=tipo if tipo in dict(Comprobante.TIPOS) else 'OTRO',
                numero=_texto(fila[5])[:40] or 's/n', importe=importe, motivo='servicio', observaciones=obs[:200]))
        else:
            avisos.append(f'Cuenta corriente {fecha:%d/%m/%Y}: no sé qué es "{movimiento or "sin tipo"}" por $ {pesos_texto(importe)}.')

    # Pagos y facturas a los meses, del más viejo al más nuevo
    falta_pagar = {l.pk: l.importe(FACTURADA) for l in meses}
    for p in sorted(pagos, key=lambda p: p.fecha):
        sobra = _repartir(p.importe_ars, meses, falta_pagar, lambda liq, imp, p=p: ImputacionPago.objects.create(
            pago=p, liquidacion=liq, parte=FACTURADA, importe=imp, observaciones='Aplicado al importar'))
        forzar_efectivo(p)
        if sobra > 0:
            avisos.append(f'Pago del {p.fecha:%d/%m/%Y}: sobran $ {pesos_texto(sobra)} sin aplicar (pagó de más).')
    falta_facturar = {l.pk: l.importe(FACTURADA) for l in meses}
    for c in sorted(facturas, key=lambda c: c.fecha):
        sobra = _repartir(c.importe, meses, falta_facturar, lambda liq, imp, c=c: ImputacionComprobante.objects.create(
            comprobante=c, liquidacion=liq, parte=FACTURADA, importe=imp, observaciones='Aplicado al importar'))
        forzar_efectivo(c)
        if sobra > 0:
            avisos.append(f'{c}: sobran $ {pesos_texto(sobra)} sin aplicar.')

    if especiales:
        avisos.append(f'{len(especiales)} viajes especiales cargados en el rubro Especiales (sin factura): '
                      f'$ {pesos_texto(sum((f["neto"] for f in especiales), Decimal(0)))} neto.')
    return {
        'rubro': 'Educativo', 'liquidaciones': len(meses), 'servicios': len(filas) - len(especiales),
        'entregas': 0, 'articulos': 0,
        'pagos': len(pagos), 'imputaciones_pagos': ImputacionPago.objects.filter(pago__rubro=EDUCATIVO).count(),
        'comprobantes': len(facturas),
        'imputaciones_comprobantes': ImputacionComprobante.objects.filter(comprobante__rubro=EDUCATIVO).count(),
        'avisos': avisos,
    }

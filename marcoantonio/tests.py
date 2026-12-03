import io
from datetime import date, datetime
from decimal import Decimal

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import control, importador
from .models import (EFECTIVO, FACTURADA, Articulo, Comprobante, EntregaInsumo, ImputacionComprobante, ImputacionPago,
                     Liquidacion, Pago, ServicioMAT)


def planilla_de_prueba():
    """Planilla chica con la misma forma que "PL - MARCO ANTONIO TOURS NACIONAL 2026" (sin datos reales)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'LIQUIDACIONES'
    ws['B3'] = 0.105
    ws.append([])
    ws.cell(6, 1, 'LIQ-2026-01'); ws.cell(6, 3, datetime(2026, 1, 31)); ws.cell(6, 8, 1000000); ws.cell(6, 9, 0.5)
    ws.cell(7, 1, 'LIQ-2026-02'); ws.cell(7, 3, datetime(2026, 2, 28)); ws.cell(7, 8, 400000); ws.cell(7, 9, 0)

    p = wb.create_sheet('PAGOS')
    filas = [('P-001', datetime(2026, 1, 10), 'EFECTIVO', 'USD', 100, 1000, None, 'REC M', 'M1', None, None, 'Pago a cuenta'),
             ('P-002', datetime(2026, 1, 15), 'TRANSFERENCIA', 'ARS', 552500, 1, None, 'REC A', '700', None, None,
              'Galicia / Pago informado contra FACA A00008-00000339'),
             ('P-003', datetime(2026, 2, 5), 'TRANSFERENCIA', 'ARS', 50000, 1, None, 'REC A', '701', None, None, 'BBVA')]
    for i, f in enumerate(filas, start=4):
        for j, v in enumerate(f, start=1):
            p.cell(i, j, v)

    f = wb.create_sheet('FACTURAS')
    for i, fila in enumerate([('F-001', datetime(2026, 1, 15), 'FAC A', 'A00008-00000339', 'TRANSFERENCIA', 552500, None,
                               None, None, 'Factura/pago a cuenta', 'PAGO'),
                              ('F-002', datetime(2026, 3, 2), 'FAC M', '00020-00000405', 'EFECTIVO', 500000, None, None,
                               None, 'LIQUIDACION ENERO', 'CIERRE')], start=4):
        for j, v in enumerate(fila, start=1):
            f.cell(i, j, v)

    ip = wb.create_sheet('IMPUTACION PAGOS')
    for i, fila in enumerate([('P-001', 'LIQ-2026-01', 'EFECTIVO NETO', 100000),
                              ('P-002', 'LIQ-2026-01', 'TRANSFERENCIA c/IVA', 552500)], start=4):
        for j, v in enumerate(fila, start=1):
            ip.cell(i, j, v)
    ic = wb.create_sheet('IMPUTACION FACTURAS')
    for i, fila in enumerate([('F-001', 'LIQ-2026-01', 'TRANSFERENCIA c/IVA', 552500),
                              ('F-002', 'LIQ-2026-01', 'EFECTIVO NETO', 500000)], start=4):
        for j, v in enumerate(fila, start=1):
            ic.cell(i, j, v)

    m = wb.create_sheet('03-2026')  # mes con detalle y sin fila en LIQUIDACIONES
    m['D3'] = 'VALOR AGUA UNIT.'; m['E3'] = 400
    for j, t in enumerate(['FECHA', 'UNIDAD', 'SERVICIO', 'TARIFA MÍNIMA', 'TARIFA INTERMEDIA', 'TARIFA ÓPTIMA',
                           'TARIFA VENDIDA', 'TARIFA SELECCIONADA', 'UNID. AGUA'], start=1):
        m.cell(6, j, t)
    for j, v in enumerate([datetime(2026, 3, 5), 'MINIBUS', 'CACHI', 800000, 900000, 1000000, 'ÓPTIMA', 1000000, 10], start=1):
        m.cell(7, j, v)
    m['A8'] = 'TOTALES'
    m['A10'] = 'INSUMOS'; m['B10'] = 'COLACIONES'
    for j, t in enumerate(['CÓDIGO', 'ARTÍCULO', 'CANTIDAD', None, 'TOTAL', 'PRECIO'], start=1):
        if t:
            m.cell(11, j, t)
    m['C12'] = datetime(2026, 3, 5); m['D12'] = datetime(2026, 3, 6)
    m['A13'] = 300; m['B13'] = 'Galletas'; m['C13'] = 10; m['D13'] = 5; m['E13'] = 15; m['F13'] = 3000
    m['A14'] = 'TOTAL SECCIÓN'
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


class ModeloTest(TestCase):
    def test_liquidacion_en_dos_partes(self):
        liq = Liquidacion.objects.create(periodo=date(2026, 8, 1), precio_agua=Decimal(455))
        ServicioMAT.objects.create(liquidacion=liq, fecha=date(2026, 8, 12), unidad='DOBLE PISO', servicio='COCHABAMBA',
                                   tarifa_minima=7200000, tarifa_intermedia=7800000, tarifa_optima=8100000,
                                   tarifa_elegida='intermedia', unidades_agua=324)
        art = Articulo.objects.create(codigo=200, nombre='Turrón', precio=Decimal('255.20'))
        EntregaInsumo.objects.create(liquidacion=liq, fecha=date(2026, 8, 11), articulo=art, cantidad=432,
                                     precio_unitario=Decimal('255.2'))
        # 7.800.000 + 324 × 455 + 432 × 255,20
        self.assertEqual(liq.neto(), Decimal('7800000') + Decimal('147420') + Decimal('110246.40'))
        self.assertEqual(liq.importe(FACTURADA), liq.facturada_neto() + liq.facturada_iva())
        self.assertEqual(liq.facturada_iva(), (liq.facturada_neto() * Decimal('0.105')).quantize(Decimal('0.01')))
        self.assertEqual(liq.importe(EFECTIVO) + liq.facturada_neto(), liq.neto())
        # Pago imputado a la parte en efectivo
        pago = Pago.objects.create(fecha=date(2026, 9, 3), medio='efectivo', importe_origen=1000000)
        ImputacionPago.objects.create(pago=pago, liquidacion=liq, parte=EFECTIVO, importe=1000000)
        self.assertEqual(liq.saldo(EFECTIVO), liq.importe(EFECTIVO) - 1000000)
        self.assertEqual(liq.saldo(FACTURADA), liq.importe(FACTURADA))
        # Un pago anulado deja de contar
        pago.anulado = True
        pago.save()
        self.assertEqual(liq.saldo(EFECTIVO), liq.importe(EFECTIVO))

    def test_comprobante_anticipado(self):
        liq = Liquidacion.objects.create(periodo=date(2026, 4, 1), fecha_cierre=date(2026, 4, 30), neto_manual=100)
        c = Comprobante.objects.create(fecha=date(2026, 2, 14), tipo='FAC A', numero='1-344', importe=100, motivo='a_cuenta')
        ImputacionComprobante.objects.create(comprobante=c, liquidacion=liq, parte=FACTURADA, importe=50)
        self.assertEqual(c.anticipos()[0][1], 'antes del mes liquidado')
        self.assertEqual(c.sin_imputar(), 50)


class ImportadorTest(TestCase):
    def test_importa_la_planilla(self):
        r = importador.importar(planilla_de_prueba())
        self.assertEqual((r['liquidaciones'], r['pagos'], r['comprobantes']), (3, 3, 2))
        enero = Liquidacion.objects.get(periodo=date(2026, 1, 1))
        self.assertEqual(enero.neto(), 1000000)
        self.assertEqual(enero.importe(EFECTIVO), 500000)
        self.assertEqual(enero.importe(FACTURADA), Decimal('552500.00'))   # 500.000 + IVA 10,5%
        self.assertEqual(enero.saldo(FACTURADA), 0)
        self.assertEqual(enero.saldo(EFECTIVO), 400000)
        febrero = Liquidacion.objects.get(periodo=date(2026, 2, 1))
        self.assertEqual((febrero.importe(FACTURADA), febrero.importe(EFECTIVO)), (0, 400000))
        # Pago en dólares, recibo y vínculo con la factura que nombra la observación
        usd = Pago.objects.get(ref_planilla='P-001')
        self.assertEqual(usd.importe_ars, 100000)
        self.assertEqual(Pago.objects.get(ref_planilla='P-002').comprobante.numero, 'A00008-00000339')
        # Mes con detalle (marzo): abierto, calculado desde servicios + agua + insumos
        marzo = Liquidacion.objects.get(periodo=date(2026, 3, 1))
        self.assertFalse(marzo.cerrada)
        self.assertEqual(marzo.neto(), Decimal('1000000') + Decimal('4000') + Decimal('3000'))
        self.assertEqual(EntregaInsumo.objects.count(), 2)
        self.assertEqual(Articulo.objects.get(codigo=300).precio, Decimal('200.00'))
        # Reimportar reemplaza (no duplica)
        importador.importar(planilla_de_prueba())
        self.assertEqual(Pago.objects.count(), 3)

    def test_controles_y_cuenta_corriente(self):
        importador.importar(planilla_de_prueba())
        cc = control.cuenta_corriente()
        # Cerradas: enero (552.500 + 500.000) y febrero (400.000). Recibido: 100.000 + 552.500 + 50.000
        self.assertEqual(cc['total_liquidado'], Decimal('1452500.00'))
        self.assertEqual(cc['recibido'], Decimal('702500.00'))
        self.assertEqual(cc['saldo'], Decimal('750000.00'))
        self.assertEqual(cc['en_curso'], Decimal('1059867.50'))   # marzo abierta: 1.007.000 + IVA de la mitad facturada
        c = control.controles()
        self.assertEqual([p.ref_planilla for p in c['transferencias_sin_factura']], ['P-003'])
        self.assertEqual([p.ref_planilla for p, _ in c['pagos_sin_imputar']], ['P-003'])
        self.assertTrue(any(comp.ref_planilla == 'F-001' and motivo == 'antes del cierre' for comp, _, motivo in c['anticipados']))
        self.assertTrue(any(liq.periodo == date(2026, 2, 1) for liq, _ in c['pendiente_facturar']) is False)


class VistasTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('tatiana', 't@x.com', 'clave-segura-123')
        self.client.force_login(self.user)

    def test_pantallas(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        archivo = SimpleUploadedFile('mat.xlsx', planilla_de_prueba())
        r = self.client.post(reverse('marcoantonio:importar'), {'archivo': archivo, 'confirmar': 'on'})
        self.assertContains(r, 'Planilla importada')
        self.assertContains(self.client.get(reverse('marcoantonio:tablero', args=['emisivo'])), 'Parte en efectivo sin factura')
        liq = Liquidacion.objects.get(periodo=date(2026, 3, 1))
        r = self.client.get(reverse('marcoantonio:liquidacion', args=[liq.pk]))
        self.assertContains(r, 'CACHI')
        self.assertContains(r, 'Galletas')
        for rubro in ('educativo', 'especiales', 'emisivo'):
            for nombre in ('salidas', 'tablero', 'pagos', 'comprobantes', 'pago_nuevo', 'comprobante_nuevo',
                           'liquidacion_nueva', 'salida_nueva'):
                self.assertEqual(self.client.get(reverse(f'marcoantonio:{nombre}', args=[rubro])).status_code, 200,
                                 (rubro, nombre))
        for nombre in ('panel', 'articulos', 'importar'):
            self.assertEqual(self.client.get(reverse(f'marcoantonio:{nombre}')).status_code, 200, nombre)
        self.assertEqual(liq.rubro, 'emisivo')
        r = self.client.get(reverse('marcoantonio:excel'))
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        self.assertEqual(wb.sheetnames, ['Liquidaciones', 'Salidas', 'Pagos', 'Comprobantes', 'Imputaciones'])

    def test_cargar_pago_imputado_y_cerrar(self):
        liq = Liquidacion.objects.create(periodo=date(2026, 9, 1), neto_manual=200000)
        datos = {'fecha': '2026-10-01', 'medio': 'transferencia', 'moneda': 'ARS', 'importe_origen': '110500',
                 'tipo_cambio': '1', 'banco_referencia': 'Galicia', 'tipo_recibo': 'REC A', 'numero_recibo': '800',
                 'comprobante': '', 'observaciones': '',
                 'imp-TOTAL_FORMS': '2', 'imp-INITIAL_FORMS': '0', 'imp-MIN_NUM_FORMS': '0', 'imp-MAX_NUM_FORMS': '1000',
                 'imp-0-liquidacion': liq.pk, 'imp-0-parte': FACTURADA, 'imp-0-importe': '110500', 'imp-0-observaciones': ''}
        r = self.client.post(reverse('marcoantonio:pago_nuevo', args=['emisivo']), datos)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(liq.saldo(FACTURADA), 0)
        self.client.post(reverse('marcoantonio:liquidacion_cerrar', args=[liq.pk]))
        liq.refresh_from_db()
        self.assertTrue(liq.cerrada)
        art = Articulo.objects.create(codigo=1, nombre='Alfajor', precio=300)
        self.client.post(reverse('marcoantonio:entrega_nueva', args=[liq.pk]),
                         {'fecha': '2026-09-10', 'articulo': art.pk, 'cantidad': '4', 'observaciones': ''})
        self.assertEqual(liq.entregas.get().total, Decimal('1200.00'))

    def test_sin_permiso(self):
        self.client.force_login(User.objects.create_user('otro', password='x'))
        self.assertEqual(self.client.get(reverse('marcoantonio:tablero', args=['emisivo'])).status_code, 403)


class SalidasTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('tatiana', 't@x.com', 'clave-segura-123')
        self.client.force_login(self.user)

    def _salida(self, liq, dia, precio):
        return ServicioMAT.objects.create(liquidacion=liq, fecha=date(2026, 10, dia), unidad='DP', servicio=f'S{dia}',
                                          tarifa_elegida='otra', tarifa_otra=precio)

    def test_reparto_y_estados(self):
        liq = Liquidacion.objects.create(periodo=date(2026, 10, 1), porcentaje_facturado=0)
        s1, s2 = self._salida(liq, 5, 1000000), self._salida(liq, 20, 500000)
        art = Articulo.objects.create(codigo=7, nombre='Alfajor', precio=100)
        EntregaInsumo.objects.create(liquidacion=liq, servicio=s1, fecha=date(2026, 10, 5), articulo=art,
                                     cantidad=10, precio_unitario=100)
        self.assertEqual(s1.neto(), Decimal('1001000'))
        self.assertEqual(s1.estado_pagos()['estado'], 'pendiente')
        # Pago a cuenta del mes: se reparte de la salida más vieja a la más nueva
        pago = Pago.objects.create(fecha=date(2026, 10, 25), medio='efectivo', importe_origen=1200000)
        ImputacionPago.objects.create(pago=pago, liquidacion=liq, parte=EFECTIVO, importe=1200000)
        rep = liq.reparto_pagos()
        self.assertEqual(s1.estado_pagos(rep)['estado'], 'pagada')
        e2 = s2.estado_pagos(rep)
        self.assertEqual(e2['estado'], 'parcial')
        self.assertEqual(e2['saldo'], Decimal('301000'))
        # Pago directo a la segunda salida
        pago2 = Pago.objects.create(fecha=date(2026, 10, 28), medio='efectivo', importe_origen=301000)
        ImputacionPago.objects.create(pago=pago2, liquidacion=liq, servicio=s2, parte=EFECTIVO, importe=301000)
        self.assertEqual(s2.estado_pagos(liq.reparto_pagos())['estado'], 'pagada')

    def test_pantallas_de_salidas(self):
        datos = {'fecha': '2026-10-14', 'unidad': 'DOBLE PISO', 'servicio': 'CAFAYATE', 'tarifa_minima': '',
                 'tarifa_intermedia': '', 'tarifa_optima': '', 'tarifa_elegida': 'otra', 'tarifa_otra': '2000000',
                 'unidades_agua': '0', 'observaciones': ''}
        r = self.client.post(reverse('marcoantonio:salida_nueva', args=['emisivo']), datos)
        sal = ServicioMAT.objects.get()
        self.assertRedirects(r, reverse('marcoantonio:salida', args=[sal.pk]))
        self.assertEqual(sal.liquidacion.periodo, date(2026, 10, 1))
        art = Articulo.objects.create(codigo=3, nombre='Agua saborizada', precio=500)
        self.client.post(reverse('marcoantonio:salida_insumo', args=[sal.pk]),
                         {'fecha': '2026-10-14', 'articulo': art.pk, 'cantidad': '40', 'observaciones': ''})
        # Un insumo que no está en el catálogo: se agrega al catálogo
        self.client.post(reverse('marcoantonio:salida_insumo', args=[sal.pk]),
                         {'fecha': '2026-10-14', 'articulo': '', 'cantidad': '2', 'observaciones': '',
                          'otro_nombre': 'Bolsas de residuos', 'otro_precio': '1500', 'otro_categoria': 'limpieza'})
        self.assertEqual(sal.total_insumos(), Decimal('23000.00'))
        self.assertEqual(Articulo.objects.get(nombre='Bolsas de residuos').codigo, 4)
        # Sin artículo ni nombre no se agrega
        self.client.post(reverse('marcoantonio:salida_insumo', args=[sal.pk]),
                         {'fecha': '2026-10-14', 'articulo': '', 'cantidad': '2', 'observaciones': ''})
        self.assertEqual(sal.insumos.count(), 2)
        r = self.client.get(reverse('marcoantonio:salida', args=[sal.pk]))
        self.assertContains(r, 'Agua saborizada')
        self.assertContains(r, 'Debe $')
        self.assertContains(self.client.get(reverse('marcoantonio:salidas', args=['emisivo'])), 'CAFAYATE')
        self.assertContains(self.client.get(reverse('marcoantonio:liquidacion', args=[sal.liquidacion_id])), 'CAFAYATE')
        r = self.client.get(reverse('marcoantonio:pago_nuevo', args=['emisivo']) + f'?liquidacion={sal.liquidacion_id}')
        self.assertContains(r, 'CAFAYATE')
        self.assertContains(r, f'<option value="{sal.liquidacion_id}" selected')
        # Pago del mes: cubre la salida
        total = sal.total()
        datos = {'fecha': '2026-10-30', 'medio': 'efectivo', 'moneda': 'ARS', 'importe_origen': str(total),
                 'tipo_cambio': '1', 'banco_referencia': '', 'tipo_recibo': '', 'numero_recibo': '',
                 'comprobante': '', 'observaciones': '',
                 'imp-TOTAL_FORMS': '2', 'imp-INITIAL_FORMS': '0', 'imp-MIN_NUM_FORMS': '0', 'imp-MAX_NUM_FORMS': '1000',
                 'imp-0-liquidacion': sal.liquidacion_id, 'imp-0-parte': EFECTIVO,
                 'imp-0-importe': str(sal.importe(EFECTIVO)), 'imp-0-observaciones': '',
                 'imp-1-liquidacion': sal.liquidacion_id, 'imp-1-parte': FACTURADA,
                 'imp-1-importe': str(sal.importe(FACTURADA)), 'imp-1-observaciones': ''}
        r = self.client.post(reverse('marcoantonio:pago_nuevo', args=['emisivo']), datos)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ImputacionPago.objects.filter(liquidacion=sal.liquidacion, servicio=None).count(), 2)
        self.assertEqual(sal.estado_pagos()['estado'], 'pagada')
        # La ficha muestra qué pago la cubrió
        aplic = sal.liquidacion.aplicaciones_pagos()[sal.pk]
        self.assertEqual(sum(a['importe'] for a in aplic), sal.total())
        self.assertContains(self.client.get(reverse('marcoantonio:salida', args=[sal.pk])), 'Pagada')
        self.assertContains(self.client.get(reverse('marcoantonio:salidas', args=['emisivo']) + '?estado=pagadas'), 'CAFAYATE')


class FacturaMTest(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser('tatiana', 't@x.com', 'clave-segura-123'))
        self.liq = Liquidacion.objects.create(periodo=date(2026, 9, 1), neto_manual=200000)

    def _imp(self, parte, importe):
        return {'imp-TOTAL_FORMS': '1', 'imp-INITIAL_FORMS': '0', 'imp-MIN_NUM_FORMS': '0', 'imp-MAX_NUM_FORMS': '1000',
                'imp-0-liquidacion': self.liq.pk, 'imp-0-parte': parte, 'imp-0-importe': importe, 'imp-0-observaciones': ''}

    def test_factura_m_y_su_pago_van_al_efectivo(self):
        datos = {'fecha': '2026-10-02', 'tipo': 'FAC M', 'numero': '00020-00000411', 'importe': '100000',
                 'motivo': 'cierre', 'observaciones': '', **self._imp(FACTURADA, '100000')}
        self.client.post(reverse('marcoantonio:comprobante_nuevo', args=['emisivo']), datos)
        fac = Comprobante.objects.get()
        self.assertTrue(fac.en_negro)
        self.assertEqual(fac.imputaciones.get().parte, EFECTIVO)
        # Un pago con recibo A pero que paga la factura M también es en negro
        datos = {'fecha': '2026-10-05', 'medio': 'transferencia', 'moneda': 'ARS', 'importe_origen': '100000',
                 'tipo_cambio': '1', 'banco_referencia': '', 'tipo_recibo': 'REC A', 'numero_recibo': '1',
                 'comprobante': fac.pk, 'observaciones': '', **self._imp(FACTURADA, '100000')}
        self.client.post(reverse('marcoantonio:pago_nuevo', args=['emisivo']), datos)
        pago = Pago.objects.get()
        self.assertTrue(pago.en_negro)
        self.assertEqual(pago.imputaciones.get().parte, EFECTIVO)
        self.assertEqual(self.liq.saldo(FACTURADA), self.liq.importe(FACTURADA))
        # Una factura A no se toca
        datos = {'fecha': '2026-10-02', 'tipo': 'FAC A', 'numero': '00008-00000400', 'importe': '110500',
                 'motivo': 'cierre', 'observaciones': '', **self._imp(FACTURADA, '110500')}
        self.client.post(reverse('marcoantonio:comprobante_nuevo', args=['emisivo']), datos)
        self.assertEqual(Comprobante.objects.get(tipo='FAC A').imputaciones.get().parte, FACTURADA)
        self.assertContains(self.client.get(reverse('marcoantonio:comprobantes', args=['emisivo'])), 'en negro')


class RubrosTest(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser('tatiana', 't@x.com', 'clave-segura-123'))

    def _salida(self, rubro, servicio):
        datos = {'fecha': '2026-11-10', 'unidad': 'MINIBUS', 'servicio': servicio, 'tarifa_minima': '',
                 'tarifa_intermedia': '', 'tarifa_optima': '', 'tarifa_elegida': 'otra', 'tarifa_otra': '1000000',
                 'unidades_agua': '0', 'observaciones': ''}
        self.client.post(reverse('marcoantonio:salida_nueva', args=[rubro]), datos)
        return ServicioMAT.objects.get(servicio=servicio)

    def test_cada_rubro_por_separado(self):
        edu = self._salida('educativo', 'COLEGIO A CACHI')
        esp = self._salida('especiales', 'CONTRATO ESPECIAL')
        emi = self._salida('emisivo', 'MENDOZA')
        # Mismo mes, una liquidación por rubro, cada una con su forma de cobro
        self.assertEqual(Liquidacion.objects.filter(periodo=date(2026, 11, 1)).count(), 3)
        self.assertEqual(edu.importe(EFECTIVO), 0)                      # educativo: todo facturado
        self.assertEqual(edu.importe(FACTURADA), Decimal('1105000.00'))
        self.assertEqual(esp.importe(FACTURADA), 0)                     # especiales: todo sin factura
        self.assertEqual(esp.importe(EFECTIVO), Decimal('1000000.00'))
        self.assertEqual(emi.importe(EFECTIVO), Decimal('500000.00'))   # emisivo: mitad y mitad
        # Cada pestaña muestra solo lo suyo
        r = self.client.get(reverse('marcoantonio:salidas', args=['educativo']))
        self.assertContains(r, 'COLEGIO A CACHI')
        self.assertNotContains(r, 'MENDOZA')
        # Un pago de especiales solo se puede aplicar a meses de especiales
        r = self.client.get(reverse('marcoantonio:pago_nuevo', args=['especiales']))
        self.assertEqual(list(r.context['formset'].forms[0].fields['liquidacion'].queryset), [esp.liquidacion])
        datos = {'fecha': '2026-11-20', 'medio': 'efectivo', 'moneda': 'ARS', 'importe_origen': '1000000',
                 'tipo_cambio': '1', 'banco_referencia': '', 'tipo_recibo': '', 'numero_recibo': '',
                 'comprobante': '', 'observaciones': '',
                 'imp-TOTAL_FORMS': '1', 'imp-INITIAL_FORMS': '0', 'imp-MIN_NUM_FORMS': '0', 'imp-MAX_NUM_FORMS': '1000',
                 'imp-0-liquidacion': emi.liquidacion_id, 'imp-0-parte': EFECTIVO, 'imp-0-importe': '1000000',
                 'imp-0-observaciones': ''}
        r = self.client.post(reverse('marcoantonio:pago_nuevo', args=['especiales']), datos)
        self.assertEqual(r.status_code, 200)   # rechazado: ese mes es de otro rubro
        datos['imp-0-liquidacion'] = esp.liquidacion_id
        r = self.client.post(reverse('marcoantonio:pago_nuevo', args=['especiales']), datos)
        self.assertRedirects(r, reverse('marcoantonio:pagos', args=['especiales']))
        self.assertEqual(Pago.objects.get().rubro, 'especiales')
        self.assertEqual(esp.estado_pagos()['estado'], 'pagada')
        self.assertEqual(emi.estado_pagos()['estado'], 'pendiente')
        # Panel general con los tres rubros
        r = self.client.get(reverse('marcoantonio:panel'))
        for nombre in ('Educativo', 'Especiales', 'Emisivo en bus'):
            self.assertContains(r, nombre)


def planilla_educativo():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'SERVICIOS CONTRATADOS'
    ws.append(['SERVICIOS CONTRATADOS'])
    ws.append(['N° SVC', 'MES', 'FECHA', 'ITINERARIO', 'DURACIÓN', 'VEHÍCULO', 'CANT.', 'TARIFA NETA', 'CON IVA', 'TOTAL', 'OBS'])
    ws.append([1, 'AGOSTO', datetime(2026, 8, 5), 'CITY TOURS SALTA', 'MEDIO DÍA', 'Bus 50', 1, 400000, 442000, 442000])
    ws.append([2, 'SEPTIEMBRE', datetime(2026, 9, 3), 'CAFAYATE', '1 DÍA', 'Bus 50', 2, 1000000, 1105000, 2210000, 'agregado'])
    ws.append(['TOTALES'])
    ws = wb.create_sheet('VIAJES ESPECIALES')
    ws.append(['VIAJES ESPECIALES'])
    ws.append(['N° SVC', 'MES', 'FECHA', 'ITINERARIO', 'DURACIÓN', 'VEHÍCULO', 'CANT.', 'NETO', 'IVA', 'T NETO', 'T IVA', 'OBS'])
    ws.append([3, 'AGOSTO', datetime(2026, 8, 16), 'SALTA/JUJUY/SALTA', '1 DÍA', 'Bus 50', 1, 600000, 663000, 600000, 663000])
    ws.append(['TOTALES'])
    ws = wb.create_sheet('CUENTA CORRIENTE')
    ws.append(['CUENTA CORRIENTE'])
    ws.append(['FECHA', 'REF', 'CONCEPTO', 'TIPO MOVIMIENTO', 'TIPO COMP', 'N°', 'MEDIO', 'IVA', 'IMPORTE'])
    ws.append([datetime(2026, 5, 21), 'VARIOS', 'A cuenta', 'PAGO / RECIBO', 'REC A', '', 'TRANSFERENCIA', 0.105, 1500000])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class ImportadorEducativoTest(TestCase):
    def test_importa_educativo_sin_tocar_emisivo(self):
        emisivo = Liquidacion.objects.create(periodo=date(2026, 8, 1), neto_manual=100)
        manual = Liquidacion.objects.create(rubro='especiales', periodo=date(2026, 7, 1))
        ServicioMAT.objects.create(liquidacion=manual, fecha=date(2026, 7, 3), unidad='BUS', servicio='CARGADO A MANO')
        r = importador.importar(planilla_educativo())
        self.assertEqual((r['rubro'], r['servicios'], r['pagos'], r['liquidaciones']), ('Educativo', 2, 1, 2))
        ago = Liquidacion.objects.get(rubro='educativo', periodo=date(2026, 8, 1))
        sep = Liquidacion.objects.get(rubro='educativo', periodo=date(2026, 9, 1))
        self.assertEqual(ago.neto(), Decimal('400000.00'))           # solo el city tour
        self.assertEqual(sep.neto(), Decimal('2000000.00'))          # 2 buses × 1.000.000
        self.assertEqual(ago.importe(EFECTIVO), 0)                   # todo facturado
        self.assertTrue(ago.cerrada)
        # El viaje especial va a Especiales, todo sin factura
        esp = Liquidacion.objects.get(rubro='especiales', periodo=date(2026, 8, 1))
        self.assertEqual((esp.importe(EFECTIVO), esp.importe(FACTURADA)), (Decimal('600000.00'), 0))
        self.assertEqual(esp.servicios.get().servicio, 'SALTA/JUJUY/SALTA')
        # El pago (de los servicios contratados) cubre agosto (442.000) y el resto va a septiembre
        self.assertEqual(ago.saldo(FACTURADA), 0)
        self.assertEqual(sep.pagado(FACTURADA), Decimal('1058000.00'))
        self.assertFalse(esp.imputaciones_pagos.exists())
        self.assertTrue(Liquidacion.objects.filter(pk=emisivo.pk).exists())
        # Volver a importar no duplica ni borra lo cargado a mano en Especiales
        importador.importar(planilla_educativo())
        self.assertEqual(ServicioMAT.objects.filter(liquidacion__rubro='educativo').count(), 2)
        self.assertEqual(ServicioMAT.objects.filter(liquidacion__rubro='especiales').count(), 2)
        self.assertTrue(ServicioMAT.objects.filter(servicio='CARGADO A MANO').exists())


class FacturacionPorSalidaTest(TestCase):
    def test_con_o_sin_iva_y_guia(self):
        liq = Liquidacion.objects.create(rubro='especiales', periodo=date(2026, 11, 1), porcentaje_facturado=0)
        sin = ServicioMAT.objects.create(liquidacion=liq, fecha=date(2026, 11, 21), unidad='PISO ELEVADO',
                                         servicio='SALINAS GRANDES', tarifa_elegida='otra', tarifa_otra=1250000,
                                         importe_guia=80000)
        con = ServicioMAT.objects.create(liquidacion=liq, fecha=date(2026, 11, 22), unidad='PISO ELEVADO',
                                         servicio='CAFAYATE', tarifa_elegida='otra', tarifa_otra=1100000,
                                         facturacion='con_iva')
        self.assertEqual(sin.neto(), Decimal('1330000.00'))                 # tarifa + guía
        self.assertEqual((sin.importe(FACTURADA), sin.importe(EFECTIVO)), (0, Decimal('1330000.00')))
        self.assertEqual((con.importe(FACTURADA), con.importe(EFECTIVO)), (Decimal('1215500.00'), 0))
        # El mes suma cada salida con su forma de cobro
        self.assertEqual(liq.neto(), Decimal('2430000.00'))
        self.assertEqual(liq.facturada_neto(), Decimal('1100000.00'))
        self.assertEqual(liq.importe(FACTURADA), Decimal('1215500.00'))
        self.assertEqual(liq.importe(EFECTIVO), Decimal('1330000.00'))
        self.assertEqual(liq.resto_del_mes(FACTURADA), 0)


class PagoPorViajeTest(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser('tatiana', 't@x.com', 'clave-segura-123'))

    def test_pagar_un_viaje_en_particular(self):
        liq = Liquidacion.objects.create(rubro='especiales', periodo=date(2026, 11, 1), porcentaje_facturado=0)
        viejo = ServicioMAT.objects.create(liquidacion=liq, fecha=date(2026, 11, 6), unidad='BUS', servicio='CABA',
                                           tarifa_elegida='otra', tarifa_otra=8200000)
        nuevo = ServicioMAT.objects.create(liquidacion=liq, fecha=date(2026, 11, 22), unidad='PISO ELEVADO',
                                           servicio='CAFAYATE', tarifa_elegida='otra', tarifa_otra=1100000)
        # Desde la ficha del viaje: el formulario ya viene con ese viaje y lo que le falta
        r = self.client.get(reverse('marcoantonio:pago_nuevo', args=['especiales']) + f'?salida={nuevo.pk}')
        inicial = r.context['formset'].forms[0].initial
        self.assertEqual((inicial['servicio'], inicial['parte'], inicial['importe']), (nuevo.pk, EFECTIVO, Decimal('1100000.00')))
        # Se elige "con factura" por error: como el viaje va sin factura, se aplica a la parte en efectivo
        datos = {'fecha': '2026-11-30', 'medio': 'efectivo', 'moneda': 'ARS', 'importe_origen': '1100000',
                 'tipo_cambio': '1', 'banco_referencia': '', 'tipo_recibo': '', 'numero_recibo': '',
                 'comprobante': '', 'observaciones': '',
                 'imp-TOTAL_FORMS': '1', 'imp-INITIAL_FORMS': '0', 'imp-MIN_NUM_FORMS': '0', 'imp-MAX_NUM_FORMS': '1000',
                 'imp-0-servicio': nuevo.pk, 'imp-0-liquidacion': '', 'imp-0-parte': FACTURADA,
                 'imp-0-importe': '1100000', 'imp-0-observaciones': ''}
        r = self.client.post(reverse('marcoantonio:pago_nuevo', args=['especiales']), datos)
        self.assertEqual(r.status_code, 302)
        imp = ImputacionPago.objects.get()
        self.assertEqual((imp.servicio, imp.liquidacion, imp.parte), (nuevo, liq, EFECTIVO))
        # Paga ese viaje, no el más viejo
        rep = liq.reparto_pagos()
        self.assertEqual(nuevo.estado_pagos(rep)['estado'], 'pagada')
        self.assertEqual(viejo.estado_pagos(rep)['estado'], 'pendiente')
        self.assertContains(self.client.get(reverse('marcoantonio:salida', args=[nuevo.pk])), 'Pagada')
        # Un viaje de otro rubro no se puede elegir
        otro = Liquidacion.objects.create(rubro='emisivo', periodo=date(2026, 11, 1))
        ajeno = ServicioMAT.objects.create(liquidacion=otro, fecha=date(2026, 11, 9), unidad='DP', servicio='MENDOZA')
        datos['imp-0-servicio'] = ajeno.pk
        r = self.client.post(reverse('marcoantonio:pago_nuevo', args=['especiales']), datos)
        self.assertEqual(r.status_code, 200)


class ImportadorFormatoNuevoTest(TestCase):
    def test_numeros_y_fechas_escritos_a_mano(self):
        from .importador import _dec, _fecha
        self.assertEqual(_dec('$3,360,000.00'), Decimal('3360000.00'))
        self.assertEqual(_dec('$1,820,000'), Decimal('1820000'))
        self.assertEqual(_dec('1.234.567,89'), Decimal('1234567.89'))
        self.assertEqual(_dec(950), Decimal('950'))
        self.assertEqual(_fecha('3/092026'), date(2026, 9, 3))
        self.assertEqual(_fecha('03/09/2026'), date(2026, 9, 3))
        self.assertIsNone(_fecha('TOTALES'))


class PrecioEntregaTest(TestCase):
    def test_precio_distinto_del_catalogo(self):
        self.client.force_login(User.objects.create_superuser('tatiana', 't@x.com', 'clave-segura-123'))
        liq = Liquidacion.objects.create(periodo=date(2026, 11, 1))
        art = Articulo.objects.create(codigo=200, nombre='Turrón Misky', precio=Decimal('255.20'))
        url = reverse('marcoantonio:entrega_nueva', args=[liq.pk])
        self.client.post(url, {'fecha': '2026-11-06', 'articulo': art.pk, 'cantidad': '351', 'precio': '194.86',
                               'observaciones': ''})
        self.client.post(url, {'fecha': '2026-11-07', 'articulo': art.pk, 'cantidad': '10', 'precio': '',
                               'observaciones': ''})
        a, b = liq.entregas.order_by('fecha')
        self.assertEqual((a.precio_unitario, a.total), (Decimal('194.86'), Decimal('68395.86')))
        self.assertEqual(b.precio_unitario, Decimal('255.20'))     # vacío: el del catálogo
        art.refresh_from_db()
        self.assertEqual(art.precio, Decimal('255.20'))           # el catálogo no cambia

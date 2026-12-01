from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required, user_passes_test
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import control, excel, importador
from .forms import (ArticuloForm, ComprobanteForm, EntregaForm, ImportarForm, ImputacionesComprobanteFormSet,
                    ImputacionesPagoFormSet, LiquidacionForm, PagoForm, SalidaForm, ServicioForm)
from .models import (EFECTIVO, EMISIVO, ESTADOS_PAGO, FACTURADA, FACTURADO_POR_RUBRO, NOMBRE_RUBRO, PARTES, RUBROS,
                     forzar_efectivo)
from .models import Articulo, Comprobante, EntregaInsumo, Liquidacion, Pago, ServicioMAT


def mat(vista):
    """Solo usuarios con permiso para ver la sección de Marco Antonio."""
    return login_required(permission_required('marcoantonio.view_liquidacion', raise_exception=True)(vista))


def _ctx(rubro, **datos):
    """Lo que todas las pantallas de un rubro necesitan para las pestañas."""
    return {'rubro': rubro, 'rubro_nombre': NOMBRE_RUBRO.get(rubro, ''), **datos}


@mat
def panel(request):
    """Datos generales: un resumen de cada rubro y el total de Marco Antonio."""
    rubros = []
    for clave, nombre in RUBROS:
        cc = control.cuenta_corriente(clave)
        filas = _filas_salidas(ServicioMAT.objects.filter(liquidacion__rubro=clave).select_related('liquidacion')
                               .prefetch_related('insumos__articulo', 'liquidacion__servicios__insumos__articulo',
                                                 'liquidacion__imputaciones_pagos__pago'))
        con_saldo = [f for f in filas if f['pagos']['saldo'] >= 1]
        rubros.append({'clave': clave, 'nombre': nombre, 'cc': cc, 'controles': control.controles(clave)['total'],
                       'salidas': len(filas), 'con_saldo': len(con_saldo),
                       'saldo_salidas': sum((f['pagos']['saldo'] for f in con_saldo), 0),
                       'facturado': FACTURADO_POR_RUBRO[clave]})
    total = {
        'liquidado': sum((r['cc']['total_liquidado'] for r in rubros), 0),
        'recibido': sum((r['cc']['recibido'] for r in rubros), 0),
        'saldo': sum((r['cc']['saldo'] for r in rubros), 0),
        'en_curso': sum((r['cc']['en_curso'] for r in rubros), 0),
        'facturada': sum((r['cc']['liquidado'][FACTURADA] for r in rubros), 0),
        'efectivo': sum((r['cc']['liquidado'][EFECTIVO] for r in rubros), 0),
    }
    return render(request, 'marcoantonio/panel.html', _ctx(None, rubros=rubros, total=total))


@mat
def tablero(request, rubro):
    return render(request, 'marcoantonio/tablero.html', _ctx(
        rubro, cc=control.cuenta_corriente(rubro), filas=control.filas_liquidaciones(rubro),
        controles=control.controles(rubro), partes=PARTES))


# ---------- Liquidaciones ----------

def _nueva_liquidacion(rubro, periodo=None):
    """Liquidación nueva del rubro con el %, el IVA y el agua de la última de ese rubro (o los del rubro)."""
    anterior = Liquidacion.objects.filter(rubro=rubro).order_by('-periodo').first()
    liq = Liquidacion(rubro=rubro, periodo=periodo, porcentaje_facturado=FACTURADO_POR_RUBRO[rubro])
    if anterior:
        liq.porcentaje_facturado, liq.porcentaje_iva = anterior.porcentaje_facturado, anterior.porcentaje_iva
        liq.precio_agua = anterior.precio_agua
    return liq


@mat
def liquidacion_nueva(request, rubro):
    form = LiquidacionForm(request.POST or None, instance=_nueva_liquidacion(rubro),
                           initial={'mes': timezone.localdate().replace(day=1)})
    if request.method == 'POST' and form.is_valid():
        liq = form.save()
        messages.success(request, f'Liquidación {liq.nombre_completo} creada.')
        return redirect('marcoantonio:liquidacion', liq.pk)
    return render(request, 'marcoantonio/form.html', _ctx(rubro, form=form, titulo=f'Nueva liquidación · {NOMBRE_RUBRO[rubro]}'))


@mat
def liquidacion_editar(request, pk):
    liq = get_object_or_404(Liquidacion, pk=pk)
    form = LiquidacionForm(request.POST or None, instance=liq)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Liquidación actualizada.')
        return redirect('marcoantonio:liquidacion', pk)
    return render(request, 'marcoantonio/form.html', _ctx(liq.rubro, form=form, volver=liq,
                                                          titulo=f'Editar liquidación {liq.nombre_completo}'))


def _planilla_insumos(liq):
    """Grilla como la de la planilla: artículo × día, con total y precio."""
    entregas = list(liq.entregas.select_related('articulo'))
    dias = sorted({e.fecha for e in entregas})
    secciones = {}
    for e in entregas:
        art = e.articulo
        seccion = secciones.setdefault(art.get_categoria_display(), {})
        fila = seccion.setdefault(art.pk, {'articulo': art, 'por_dia': {}, 'cantidad': 0, 'total': 0})
        fila['por_dia'][e.fecha] = fila['por_dia'].get(e.fecha, 0) + e.cantidad
        fila['cantidad'] += e.cantidad
        fila['total'] += e.total
    resultado = []
    for nombre, filas in secciones.items():
        filas = sorted(filas.values(), key=lambda f: f['articulo'].codigo)
        for f in filas:
            f['celdas'] = [f['por_dia'].get(d, '') for d in dias]
        resultado.append({'nombre': nombre, 'filas': filas, 'total': sum(f['total'] for f in filas)})
    return dias, resultado


@mat
def liquidacion(request, pk):
    liq = get_object_or_404(Liquidacion.objects.prefetch_related('servicios', 'entregas__articulo'), pk=pk)
    dias, secciones = _planilla_insumos(liq)
    suma_detalle = liq.total_servicios() + liq.total_agua() + liq.total_insumos()
    return render(request, 'marcoantonio/liquidacion.html', {
        'rubro': liq.rubro, 'rubro_nombre': liq.get_rubro_display(),
        'liq': liq, 'partes': liq.resumen(), 'dias': dias, 'secciones': secciones, 'suma_detalle': suma_detalle,
        'insumos_colacion': liq.total_insumos('colacion'), 'insumos_limpieza': liq.total_insumos('limpieza'),
        'insumos_otros': liq.total_insumos('otro'),
        'diferencia_detalle': (liq.neto_manual - suma_detalle) if liq.neto_manual is not None and (liq.servicios.exists() or liq.entregas.exists()) else None,
        'servicio_form': ServicioForm(initial={'fecha': liq.periodo}),
        'entrega_form': EntregaForm(initial={'fecha': timezone.localdate() if timezone.localdate().replace(day=1) == liq.periodo else liq.periodo}),
        'filas_salidas': _filas_salidas(liq.servicios.select_related('liquidacion').prefetch_related('insumos__articulo')),
        'resto_mes': {parte: liq.resto_del_mes(parte) for parte, _ in PARTES},
        'sobrante_pagos': liq.reparto_pagos()[None],
        'estados': ESTADOS_PAGO,
        'imputaciones_pagos': liq.imputaciones_pagos.select_related('pago', 'servicio').order_by('pago__fecha'),
        'imputaciones_comprobantes': liq.imputaciones_comprobantes.select_related('comprobante').order_by('comprobante__fecha'),
    })


@mat
@require_POST
def liquidacion_cerrar(request, pk):
    liq = get_object_or_404(Liquidacion, pk=pk)
    if liq.cerrada:
        liq.fecha_cierre = None
        messages.success(request, f'Liquidación {liq.nombre} reabierta: deja de contar en la cuenta corriente hasta que la cierres.')
    else:
        liq.fecha_cierre = timezone.localdate()
        messages.success(request, f'Liquidación {liq.nombre} cerrada: ya cuenta en la cuenta corriente.')
    liq.save(update_fields=['fecha_cierre'])
    return redirect('marcoantonio:liquidacion', pk)


@mat
@require_POST
def servicio_guardar(request, pk, servicio_pk=None):
    liq = get_object_or_404(Liquidacion, pk=pk)
    servicio = get_object_or_404(ServicioMAT, pk=servicio_pk, liquidacion=liq) if servicio_pk else ServicioMAT(liquidacion=liq)
    form = ServicioForm(request.POST, instance=servicio)
    if form.is_valid():
        form.save()
        messages.success(request, 'Servicio guardado.')
    else:
        messages.error(request, 'No se guardó el servicio: ' + ' '.join(e for es in form.errors.values() for e in es))
    return redirect('marcoantonio:liquidacion', pk)


@mat
def servicio_editar(request, pk, servicio_pk):
    liq = get_object_or_404(Liquidacion, pk=pk)
    servicio = get_object_or_404(ServicioMAT, pk=servicio_pk, liquidacion=liq)
    form = ServicioForm(request.POST or None, instance=servicio)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Servicio actualizado.')
        return redirect('marcoantonio:liquidacion', pk)
    return render(request, 'marcoantonio/form.html', _ctx(liq.rubro, form=form, volver=liq,
                                                          titulo=f'Salida del {servicio.fecha:%d/%m}'))


@mat
@require_POST
def servicio_borrar(request, pk, servicio_pk):
    get_object_or_404(ServicioMAT, pk=servicio_pk, liquidacion_id=pk).delete()
    messages.success(request, 'Servicio borrado.')
    return redirect('marcoantonio:liquidacion', pk)


@mat
@require_POST
def entrega_guardar(request, pk):
    liq = get_object_or_404(Liquidacion, pk=pk)
    form = EntregaForm(request.POST, instance=EntregaInsumo(liquidacion=liq))
    if form.is_valid():
        e = form.save()
        messages.success(request, f'Entrega cargada: {e.cantidad:g} × {e.articulo.nombre}.')
    else:
        messages.error(request, 'No se cargó la entrega: ' + ' '.join(e for es in form.errors.values() for e in es))
    return redirect('marcoantonio:liquidacion', pk)


@mat
def entregas(request, pk):
    liq = get_object_or_404(Liquidacion, pk=pk)
    return render(request, 'marcoantonio/entregas.html', _ctx(liq.rubro, liq=liq, salidas=liq.servicios.all(),
                                                              entregas=liq.entregas.select_related('articulo', 'servicio')))


@mat
@require_POST
def entrega_borrar(request, pk, entrega_pk):
    get_object_or_404(EntregaInsumo, pk=entrega_pk, liquidacion_id=pk).delete()
    messages.success(request, 'Entrega borrada.')
    return redirect('marcoantonio:entregas', pk)


# ---------- Salidas ----------

def _liquidacion_del_mes(fecha, rubro=EMISIVO):
    """La liquidación del rubro para el mes de esa fecha; si no existe, se crea."""
    periodo = fecha.replace(day=1)
    liq = Liquidacion.objects.filter(periodo=periodo, rubro=rubro).first()
    if liq:
        return liq
    liq = _nueva_liquidacion(rubro, periodo)
    liq.save()
    return liq


def _filas_salidas(salidas):
    """Cada salida con su estado de pago (el reparto se calcula una vez por mes)."""
    repartos, filas = {}, []
    for sal in salidas:
        if sal.liquidacion_id not in repartos:
            repartos[sal.liquidacion_id] = sal.liquidacion.reparto_pagos()
        filas.append({'salida': sal, 'pagos': sal.estado_pagos(repartos[sal.liquidacion_id])})
    return filas


@mat
def salidas(request, rubro):
    estado = request.GET.get('estado', 'todas')
    mes = request.GET.get('mes', '')
    lista = ServicioMAT.objects.filter(liquidacion__rubro=rubro).select_related('liquidacion').prefetch_related(
        'insumos__articulo', 'liquidacion__servicios__insumos__articulo',
        'liquidacion__imputaciones_pagos__pago').order_by('-fecha', '-id')
    if mes:
        lista = lista.filter(liquidacion_id=mes)
    filas = _filas_salidas(lista)
    if estado == 'pendientes':
        filas = [f for f in filas if f['pagos']['estado'] in ('pendiente', 'parcial', 'sin_importe')]
    elif estado == 'pagadas':
        filas = [f for f in filas if f['pagos']['estado'] == 'pagada']
    # Agrupadas por mes (los pagos son mensuales)
    grupos = {}
    for f in filas:
        grupos.setdefault(f['salida'].liquidacion, []).append(f)
    meses_con_salidas = []
    for liq, fs in grupos.items():
        total = liq.importe(FACTURADA) + liq.importe(EFECTIVO)
        pagado = liq.pagado(FACTURADA) + liq.pagado(EFECTIVO)
        meses_con_salidas.append({'liq': liq, 'filas': fs, 'total': total, 'pagado': pagado, 'saldo': total - pagado})
    return render(request, 'marcoantonio/salidas.html', {
        'rubro': rubro, 'rubro_nombre': NOMBRE_RUBRO[rubro], 'grupos': meses_con_salidas,
        'filas': filas, 'estado': estado, 'mes': mes, 'meses': Liquidacion.objects.filter(rubro=rubro).order_by('-periodo'),
        'estados': ESTADOS_PAGO,
        'saldo_total': sum((f['pagos']['saldo'] for f in filas), 0)})


@mat
def salida_nueva(request, rubro):
    form = SalidaForm(request.POST or None, initial={'fecha': timezone.localdate()})
    if request.method == 'POST' and form.is_valid():
        salida = form.save(commit=False)
        salida.liquidacion = _liquidacion_del_mes(salida.fecha, rubro)
        salida.save()
        if salida.liquidacion.cerrada:
            messages.warning(request, f'Ojo: la liquidación de {salida.liquidacion.nombre} ya estaba cerrada.')
        messages.success(request, 'Salida cargada. Ahora podés agregar los insumos que llevó.')
        return redirect('marcoantonio:salida', salida.pk)
    return render(request, 'marcoantonio/form.html', _ctx(rubro, form=form, titulo=f'Nueva salida · {NOMBRE_RUBRO[rubro]}'))


@mat
def salida(request, pk):
    sal = get_object_or_404(ServicioMAT.objects.select_related('liquidacion'), pk=pk)
    liq = sal.liquidacion
    comprobantes = {}
    for i in liq.imputaciones_comprobantes.select_related('comprobante'):
        if not i.comprobante.anulado:
            comprobantes.setdefault(i.comprobante, []).append(i)
    return render(request, 'marcoantonio/salida.html', {
        'rubro': liq.rubro, 'rubro_nombre': liq.get_rubro_display(), 'sal': sal, 'liq': liq, 'pagos': sal.estado_pagos(), 'estados': ESTADOS_PAGO,
        'insumos': sal.insumos.select_related('articulo'),
        'aplicaciones': liq.aplicaciones_pagos()[sal.pk],
        'comprobantes_mes': list(comprobantes.items()),
        'entrega_form': EntregaForm(initial={'fecha': sal.fecha}),
    })


@mat
@require_POST
def salida_insumo(request, pk):
    sal = get_object_or_404(ServicioMAT.objects.select_related('liquidacion'), pk=pk)
    form = EntregaForm(request.POST, instance=EntregaInsumo(liquidacion=sal.liquidacion, servicio=sal))
    if form.is_valid():
        e = form.save()
        messages.success(request, f'Agregado: {e.cantidad:g} × {e.articulo.nombre} ($ {e.total:,.2f}).'.replace(',', 'X').replace('.', ',').replace('X', '.'))
    else:
        messages.error(request, 'No se agregó: ' + ' '.join(e for es in form.errors.values() for e in es))
    return redirect(reverse('marcoantonio:salida', args=[pk]) + '#insumos')


@mat
@require_POST
def salida_insumo_borrar(request, pk, entrega_pk):
    get_object_or_404(EntregaInsumo, pk=entrega_pk, servicio_id=pk).delete()
    messages.success(request, 'Insumo quitado de la salida.')
    return redirect('marcoantonio:salida', pk)


@mat
@require_POST
def entrega_asignar(request, pk, entrega_pk):
    """Pasa un insumo "del mes" a una salida (o lo devuelve al mes)."""
    entrega = get_object_or_404(EntregaInsumo, pk=entrega_pk, liquidacion_id=pk)
    salida_id = request.POST.get('servicio') or None
    entrega.servicio = get_object_or_404(ServicioMAT, pk=salida_id, liquidacion_id=pk) if salida_id else None
    entrega.save(update_fields=['servicio'])
    return redirect('marcoantonio:entregas', pk)


# ---------- Artículos ----------

@mat
def articulos(request, pk=None):
    articulo = get_object_or_404(Articulo, pk=pk) if pk else None
    form = ArticuloForm(request.POST or None, instance=articulo)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Artículo guardado. Las entregas ya cargadas mantienen su precio.')
        return redirect('marcoantonio:articulos')
    return render(request, 'marcoantonio/articulos.html', {'form': form, 'articulo': articulo,
                                                           'articulos': Articulo.objects.all()})


# ---------- Comprobantes y pagos ----------

def _guardar_con_imputaciones(request, objeto, form_clase, formset_clase, plantilla, titulo, destino, inicial=None):
    rubro = objeto.rubro
    form = form_clase(request.POST or None, instance=objeto)
    formset = formset_clase(request.POST or None, instance=objeto, prefix='imp', initial=inicial,
                            form_kwargs={'rubro': rubro})
    if request.method == 'POST' and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            guardado = form.save()
            formset.instance = guardado
            formset.save()
            cambiadas = forzar_efectivo(guardado)
        messages.success(request, f'{titulo} guardado.')
        if cambiadas:
            messages.info(request, 'Es "M" (en negro, sin IVA): lo apliqué a la parte en efectivo sin factura.')
        return redirect(destino, rubro)
    salidas_pendientes = [f for f in _filas_salidas(
        ServicioMAT.objects.filter(liquidacion__rubro=rubro).select_related('liquidacion').prefetch_related(
            'insumos__articulo', 'liquidacion__servicios__insumos__articulo', 'liquidacion__imputaciones_pagos__pago'
        ).order_by('fecha')) if f['pagos']['saldo'] >= 1]
    return render(request, plantilla, _ctx(rubro, form=form, formset=formset, titulo=titulo, objeto=objeto,
                                           pendientes=_pendientes(rubro), salidas_pendientes=salidas_pendientes))


def _pendientes(rubro):
    """Saldos por cobrar y por comprobar de cada liquidación del rubro, para ayudar a imputar."""
    filas = []
    for liq in Liquidacion.objects.filter(rubro=rubro).prefetch_related('servicios', 'entregas__articulo'):
        for parte, nombre in PARTES:
            importe = liq.importe(parte)
            if importe:
                filas.append({'liq': liq, 'parte': nombre, 'importe': importe, 'saldo': liq.saldo(parte),
                              'sin_comprobante': liq.sin_comprobante(parte)})
    return filas


@mat
def comprobantes(request, rubro):
    lista = Comprobante.objects.filter(rubro=rubro).prefetch_related('imputaciones__liquidacion', 'pagos')
    return render(request, 'marcoantonio/comprobantes.html', _ctx(rubro, comprobantes=lista))


@mat
def comprobante_form(request, rubro=None, pk=None):
    objeto = get_object_or_404(Comprobante, pk=pk) if pk else Comprobante(fecha=timezone.localdate(), rubro=rubro)
    return _guardar_con_imputaciones(request, objeto, ComprobanteForm, ImputacionesComprobanteFormSet,
                                     'marcoantonio/con_imputaciones.html', 'Comprobante', 'marcoantonio:comprobantes')


@mat
def pagos(request, rubro):
    lista = Pago.objects.filter(rubro=rubro).select_related('comprobante').prefetch_related('imputaciones__liquidacion')
    return render(request, 'marcoantonio/pagos.html', _ctx(rubro, pagos=lista))


@mat
def pago_form(request, rubro=None, pk=None):
    objeto = get_object_or_404(Pago, pk=pk) if pk else Pago(fecha=timezone.localdate(), rubro=rubro)
    inicial = None
    if objeto.pk is None:
        objeto.creado_por = request.user
        liq_id = request.GET.get('liquidacion')
        sal = ServicioMAT.objects.filter(pk=request.GET.get('salida') or 0, liquidacion__rubro=objeto.rubro).first()
        if sal:
            # Viene desde un viaje: el primer renglón ya apunta a ese viaje, con la parte que le falta cobrar
            estado = sal.estado_pagos()['partes']
            partes = [p for p in (FACTURADA, EFECTIVO) if estado[p]['saldo'] >= 1] or [FACTURADA]
            inicial = [{'servicio': sal.pk, 'liquidacion': sal.liquidacion_id, 'parte': p,
                        'importe': estado[p]['saldo'] if estado[p]['saldo'] >= 1 else None} for p in partes]
        elif liq_id and Liquidacion.objects.filter(pk=liq_id, rubro=objeto.rubro).exists():
            # Viene desde un mes: los dos renglones ya apuntan a ese mes
            inicial = [{'liquidacion': int(liq_id), 'parte': FACTURADA}, {'liquidacion': int(liq_id), 'parte': EFECTIVO}]
    return _guardar_con_imputaciones(request, objeto, PagoForm, ImputacionesPagoFormSet,
                                     'marcoantonio/con_imputaciones.html', 'Pago', 'marcoantonio:pagos', inicial)


@mat
@require_POST
def anular(request, tipo, pk):
    modelo = {'pago': Pago, 'comprobante': Comprobante}[tipo]
    objeto = get_object_or_404(modelo, pk=pk)
    objeto.anulado = not objeto.anulado
    objeto.save(update_fields=['anulado'])
    messages.success(request, f'{objeto} {"anulado: ya no cuenta en los saldos" if objeto.anulado else "vuelve a contar"}.')
    return redirect('marcoantonio:pagos' if tipo == 'pago' else 'marcoantonio:comprobantes', objeto.rubro)


# ---------- Importar y Excel ----------

@login_required
@user_passes_test(lambda u: u.is_superuser)
def importar(request):
    form = ImportarForm(request.POST or None, request.FILES or None)
    resultado = None
    if request.method == 'POST' and form.is_valid():
        try:
            resultado = importador.importar(form.cleaned_data['archivo'].read())
            messages.success(request, 'Planilla importada.')
        except importador.ErrorImportacion as e:
            messages.error(request, f'No se importó: {e}')
    return render(request, 'marcoantonio/importar.html', _ctx(None, form=form, resultado=resultado))


@mat
def descargar_excel(request):
    respuesta = HttpResponse(excel.generar(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    respuesta['Content-Disposition'] = f'attachment; filename="Marco_Antonio_Tours_{timezone.localdate():%d-%m-%Y}.xlsx"'
    return respuesta


# ---------- Desde el cotizador ----------

@mat
@require_POST
def desde_cotizacion(request, cot_pk):
    from cotizador.models import Cotizacion
    from .desde_cotizacion import crear_salida, leer_tarifas
    cot = get_object_or_404(Cotizacion, pk=cot_pk, estado=Cotizacion.ACEPTADA)
    tarifas, error = leer_tarifas(request.POST)
    if error:
        messages.error(request, error)
        return redirect('cotizador:detalle', cot.pk)
    rubro = request.POST.get('rubro') if request.POST.get('rubro') in NOMBRE_RUBRO else EMISIVO
    sal = crear_salida(cot, tarifas, rubro)
    messages.success(request, f'Listo: la cotización {cot.numero} ya es una salida de Marco Antonio '
                              f'({sal.liquidacion.nombre_completo}). Cargale los insumos que lleve.')
    if sal.liquidacion.cerrada:
        messages.warning(request, f'Ojo: la liquidación de {sal.liquidacion.nombre} ya estaba cerrada.')
    return redirect('marcoantonio:salida', sal.pk)

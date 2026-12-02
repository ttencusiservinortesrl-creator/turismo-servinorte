from django.shortcuts import render


def csrf_fallido(request, reason=''):
    """Cuando se envía un formulario desde una página que quedó vieja (por ejemplo, abierta desde antes de que se
    cerrara la sesión a las 12 horas): en vez del cartel técnico, un mensaje claro y un botón para recargarla."""
    return render(request, '403_csrf.html', {'volver': request.get_full_path()}, status=403)

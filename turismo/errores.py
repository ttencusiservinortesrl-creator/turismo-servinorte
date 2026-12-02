from urllib.parse import urlencode

from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme


def csrf_fallido(request, reason=''):
    """Cuando se envía un formulario desde una página que quedó vieja (por ejemplo, abierta desde antes de que se
    cerrara la sesión a las 12 horas o de volver a entrar en otra pestaña)."""
    if request.path == reverse('login'):
        # Página de ingreso vieja: si ya entró en otra pestaña, adentro; si no, la página de ingreso recién cargada.
        siguiente = request.POST.get('next') or request.GET.get('next') or ''
        if not url_has_allowed_host_and_scheme(siguiente, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
            siguiente = ''
        if request.user.is_authenticated:
            return redirect(siguiente or '/')
        return redirect(f"{reverse('login')}?{urlencode({'next': siguiente, 'vieja': 1} if siguiente else {'vieja': 1})}")
    # Cualquier otro formulario: un mensaje claro y un botón para recargar la página.
    return render(request, '403_csrf.html', {'volver': request.get_full_path()}, status=403)

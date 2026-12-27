"""OIDC identities are keyed by verified issuer + subject, never email."""
import logging
import secrets
import time
from functools import wraps
from authlib.integrations.django_client import OAuth
from django.conf import settings
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from .models import Identity

log = logging.getLogger(__name__)
oauth = OAuth()
oauth.register(
    name="ucn", client_id=settings.OIDC_CLIENT_ID, client_secret=settings.OIDC_CLIENT_SECRET,
    server_metadata_url=settings.OIDC_METADATA_URL,
    client_kwargs={"scope": settings.OIDC_SCOPES, "code_challenge_method": "S256"},
)

class IdentityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
    def __call__(self, request):
        request.actor = None
        identity_id = request.session.get("identity_id")
        auth_time = request.session.get("auth_time")
        if identity_id is not None:
            if isinstance(auth_time, (int,float)) and 0 <= time.time()-auth_time < settings.LOGIN_MAX_AGE:
                request.actor = Identity.objects.filter(pk=identity_id, role__in=[
                    Identity.Role.TEACHER, Identity.Role.ADMIN]).first()
            if request.actor is None:
                request.session.flush()
        return self.get_response(request)

class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
    def __call__(self, request):
        response = self.get_response(request)
        response["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'none'; "
            "img-src 'self' data:; object-src 'none'; base-uri 'self'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        if request.path.startswith("/auth/") or getattr(request, "actor", None):
            response["Cache-Control"] = "no-store"
        return response

def require_actor(view):
    @wraps(view)
    def wrapped(request,*args,**kwargs):
        if request.actor is None:
            return redirect("login")
        return view(request,*args,**kwargs)
    return wrapped

def role_for_claims(claims):
    groups = claims.get(settings.OIDC_GROUP_CLAIM)
    # Fail closed: missing/overage/malformed claim is never treated as membership.
    if not isinstance(groups, list) or not all(isinstance(g,str) for g in groups):
        return Identity.Role.DENIED
    if settings.OIDC_ADMIN_GROUP in groups:
        return Identity.Role.ADMIN
    if settings.OIDC_TEACHER_GROUP in groups:
        return Identity.Role.TEACHER
    return Identity.Role.DENIED

def verified_identity(claims):
    iss, sub, aud = claims.get("iss"), claims.get("sub"), claims.get("aud")
    if iss != settings.OIDC_ISSUER or not isinstance(sub,str) or not sub or len(sub)>255:
        raise ValueError("Invalid issuer or subject")
    audiences = [aud] if isinstance(aud,str) else aud
    if not isinstance(audiences,list) or settings.OIDC_CLIENT_ID not in audiences:
        raise ValueError("Invalid audience")
    if len(audiences)>1 and claims.get("azp") != settings.OIDC_CLIENT_ID:
        raise ValueError("Invalid authorized party")
    if claims.get("azp") is not None and claims["azp"] != settings.OIDC_CLIENT_ID:
        raise ValueError("Invalid authorized party")
    role = role_for_claims(claims)
    name = claims.get("name") or claims.get("preferred_username") or sub
    email = claims.get("email") or ""
    if not isinstance(name,str):
        name=sub
    if not isinstance(email,str):
        email=""
    identity, _ = Identity.objects.update_or_create(
        issuer=iss, subject=sub,
        defaults={"name":name[:200],"email":email[:254],"role":role,"last_login":timezone.now()},
    )
    return identity

@require_GET
def login_page(request):
    if request.actor:
        return redirect("dashboard")
    return render(request,"registry/login.html")

@require_POST
def begin_login(request):
    if request.actor:
        return redirect("dashboard")
    try:
        # Authlib stores and validates state and nonce in the server-side session.
        return oauth.ucn.authorize_redirect(request, settings.PUBLIC_BASE_URL+"/auth/callback/",
                                           nonce=secrets.token_urlsafe(32))
    except Exception as exc:
        log.warning("OIDC start failed: %s", type(exc).__name__)
        return render(request,"registry/login.html",{"login_error":"Kunne ikke kontakte loginudbyderen."},status=503)

@require_GET
def callback(request):
    try:
        token=oauth.ucn.authorize_access_token(
            request, claims_options={"iss":{"essential":True,"value":settings.OIDC_ISSUER}},
            leeway=30,
        )
        claims = token.get("userinfo")
        # In Authlib, userinfo here is the decoded/validated ID token.
        if not token.get("id_token") or not claims:
            raise ValueError("Missing validated ID token")
        identity=verified_identity(claims)
    except Exception as exc:
        # Never log authorization code, raw claims, access tokens or secrets.
        log.warning("OIDC callback failed: %s", type(exc).__name__)
        request.session.flush()
        return render(request,"registry/login.html",{"login_error":"Login kunne ikke valideres. Prøv igen eller kontakt drift."},status=401)
    request.session.flush()  # rotate and discard state/PKCE/token material
    if identity.role == Identity.Role.DENIED:
        return render(request,"registry/login.html",{"login_error":"Din OIDC-konto har ikke en godkendt underviser- eller administratorrolle."},status=403)
    request.session["identity_id"] = identity.pk
    request.session["auth_time"] = time.time()
    request.session.set_expiry(settings.LOGIN_MAX_AGE)
    return redirect("dashboard")

@require_POST
def logout(request):
    # Local application session only; IdP single sign-on session may still exist.
    request.session.flush()
    return redirect("login")

from typing import Optional
from supabase import create_client, Client
from app.core.config import settings


def get_admin_client() -> Client:
    """
    Creates and returns a Supabase client with the service role key.
    Used strictly for server-side pipeline tasks after explicit application-level
    workspace/user authorization checks.
    """
    key = settings.SUPABASE_SERVICE_ROLE_KEY
    if not settings.SUPABASE_URL or not key:
        raise ValueError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured.")
    return create_client(settings.SUPABASE_URL, key)


def get_supabase_client(access_token: Optional[str] = None) -> Client:
    """
    Creates and returns a Supabase client configured with the Anon Key.
    Fails closed if SUPABASE_ANON_KEY is absent — never escalates to service role.
    """
    if not settings.SUPABASE_URL or not settings.SUPABASE_ANON_KEY:
        raise ValueError("SUPABASE_URL and SUPABASE_ANON_KEY must be configured.")

    client = create_client(settings.SUPABASE_URL, settings.SUPABASE_ANON_KEY)
    if access_token:
        client.postgrest.auth(access_token)
    return client

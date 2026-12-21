"""Startup-only secret loading.

Cloud Run should mount Secret Manager values as environment variables.
This helper exists for environments that prefer an explicit fetch. It is
never invoked from the decide path.
"""

from __future__ import annotations


def read_secret(resource_name: str) -> str:
    from google.cloud import secretmanager  # type: ignore[import-not-found]

    client = secretmanager.SecretManagerServiceClient()
    response = client.access_secret_version(request={"name": resource_name})
    return response.payload.data.decode("utf-8")

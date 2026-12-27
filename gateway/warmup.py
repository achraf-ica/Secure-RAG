"""Pay the one-time costs at startup instead of on the first user's request.

Cold, the first /ask took ~10 s: Azure CLI token for Key Vault (~2 s), Search key from
Key Vault (~2.6 s), token for the model endpoint (~1 s), first TLS connections to the
embedding (~2.8 s) and Search (~0.8 s) endpoints. Warm requests take ~1.2 s.

Warm-up uses one tiny embedding and one search (a fraction of a cent) and no chat call:
chat shares the embedding client's connection and token. With guardrails on, it also
makes one Prompt Shields call (1 text record). Failures only log a warning.
"""

from __future__ import annotations

import logging
import time

from common import azure_clients
from common.config import Settings
from common.embeddings import embed

log = logging.getLogger("uvicorn.error")


def warm_up(settings: Settings, verifier) -> dict[str, float]:
    steps = {
        "keycloak signing keys": lambda: verifier.jwks.get_signing_keys(),
        "model token + embedding connection": lambda: embed(["warm-up"], settings=settings),
        "key vault + search connection": lambda: list(
            azure_clients.search_client(settings=settings).search(search_text="warm-up", top=1)
        ),
    }
    if settings.ablation.guardrails:  # its own token + connection; 1 text record per start
        from common.content_safety import shield

        steps["content safety connection"] = lambda: shield("hello", [], settings=settings)
    timings: dict[str, float] = {}
    for name, step in steps.items():
        start = time.perf_counter()
        try:
            step()
        except Exception as e:  # never block startup; the first request just pays the cost
            log.warning("warm-up step %r failed: %s", name, type(e).__name__)
        timings[name] = round((time.perf_counter() - start) * 1000)
    log.info("warm-up done in %d ms: %s", sum(timings.values()), timings)
    return timings

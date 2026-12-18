"""Second search path of ``find_domain_experts`` (§6 of the improvements spec): the documents whose title or abstract
is semantically close to the theme, attached to a pseudo-domain "Publications close to the subject".

It finds the experts whose publications are not linked to the selected topics. Any failure (embedding service,
toolbox) is logged and the search continues without this path.
"""

import logging

from agents.sorbobot.config import AUTHORSHIP_ROLES, SorbobotSettings
from agents.sorbobot.models import EvidenceRow
from common.embedding import get_embedding_provider
from common.semantic_params import SEMANTIC_PREFIX, VECTOR_SUFFIX

logger = logging.getLogger(__name__)

PSEUDO_DOMAIN_UID = "semantic:publications-close-to-the-subject"
PSEUDO_DOMAIN_NAME = "Publications close to the subject"

# The parameter of publications-by-theme that receives the theme, and its paired vector parameter.
THEME_PARAMETER = f"{SEMANTIC_PREFIX}theme"
THEME_VECTOR_PARAMETER = f"{THEME_PARAMETER}{VECTOR_SUFFIX}"


def is_pseudo_domain(name: str) -> bool:
    return " ".join(str(name or "").split()).casefold() == PSEUDO_DOMAIN_NAME.casefold()


class SemanticSearch:
    def __init__(self, toolbox, settings: SorbobotSettings, embedder=None):
        self._toolbox = toolbox
        self._settings = settings
        self._embedder = embedder  # built on first use from the EMBEDDING_* environment otherwise

    def _provider(self):
        if self._embedder is None:
            self._embedder = get_embedding_provider()
        return self._embedder

    async def evidence(self, theme: str) -> list[EvidenceRow]:
        """One row per (internal author, document) above the minimum score, attached to the pseudo-domain; an empty
        list when this path fails."""
        settings = self._settings
        try:
            vector = await self._provider().embed_text(theme)
            documents = await self._toolbox.publications_by_theme(
                theme, vector, settings.semantic_max_documents, AUTHORSHIP_ROLES
            )
        except Exception as exc:  # noqa: BLE001 — this path is optional: never an error for the user
            logger.warning("Semantic search skipped for %r: %r", theme, exc)
            return []
        rows = [
            EvidenceRow(
                person_uid=person.uid, display_name=person.name, doc_uid=document.uid, doc_title=document.title,
                publication_date=document.publication_date, topic_uid=PSEUDO_DOMAIN_UID, similarity=document.score,
            )
            for document in documents
            if document.score >= settings.semantic_min_score
            for person in document.contributors
        ]
        logger.info("Semantic search %r: %d document(s), %d kept above %.2f, %d author row(s)", theme, len(documents),
                    sum(1 for d in documents if d.score >= settings.semantic_min_score), settings.semantic_min_score,
                    len(rows))
        return rows

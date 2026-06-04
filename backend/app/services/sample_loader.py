from pathlib import Path

from app.core.logging_config import get_logger
from app.services.ingestion import get_ingestion_service
from app.services.metadata_store import get_metadata_store

logger = get_logger(__name__)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _samples_dir() -> Path:
    return _repo_root() / "samples"


def _display_name_for_sample(path: Path) -> str:
    name = path.stem.replace("_", " ").strip()
    if name.startswith("sample "):
        return name.title()
    return name.title()


def _category_for_sample(path: Path) -> str:
    stem = path.stem.lower()
    if "mutual" in stem and "nda" in stem:
        return "mutual_nda"
    if "nda" in stem:
        return "nda"
    if "rental" in stem or "lease" in stem:
        return "rental_agreement"
    if "employee" in stem or "employment" in stem:
        return "employment"
    if "vendor" in stem or "supplier" in stem or "msa" in stem:
        return "vendor"
    return "general"


def _policy_paths_for_category(category: str) -> list[Path]:
    samples = _samples_dir()
    if not samples.exists():
        return []
    paths: list[Path] = []
    for path in sorted(samples.glob("*")):
        if not path.is_file():
            continue
        name = path.stem.lower()
        if "polic" not in name:
            continue
        if _category_for_sample(path) == category:
            paths.append(path)
    return paths


def seed_sample_templates() -> None:
    store = get_metadata_store()
    if store.list_document_types():
        logger.info("sample_seed_skipped", reason="document types already present")
        return

    samples_dir = _samples_dir()
    if not samples_dir.exists():
        logger.warning("samples_dir_missing", path=str(samples_dir))
        return

    service = get_ingestion_service()
    allowed = {".txt", ".md", ".docx", ".pdf"}
    seeded = 0
    for path in sorted(samples_dir.glob("*")):
        if not path.is_file() or path.suffix.lower() not in allowed:
            continue
        display_name = _display_name_for_sample(path)
        category = _category_for_sample(path)
        try:
            service.ingest_file(
                path,
                display_name=display_name,
                category=category,
                description=f"Seeded sample template for {display_name}",
                policy_file_paths=_policy_paths_for_category(category),
            )
            seeded += 1
            logger.info("sample_template_seeded", file=str(path.name), category=category)
        except Exception as exc:
            logger.warning(
                "sample_template_seed_failed",
                file=str(path.name),
                category=category,
                error=str(exc),
            )
    if seeded:
        logger.info("sample_templates_seeded", count=seeded)
    else:
        logger.warning("sample_templates_seeded_none")

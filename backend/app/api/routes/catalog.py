"""Contract catalog and template matching APIs."""

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.models.schemas import (
    CatalogResponse,
    ContextualPartyRolesResponse,
    MatchTemplateRequest,
    MatchTemplateResponse,
)
from app.services.contract_catalog import (
    get_contextual_party_roles,
    list_categories,
    list_intents,
    list_party_roles,
    list_requirement_topics,
    list_templates,
)
from app.services.template_matcher import match_templates

router = APIRouter(prefix="/catalog", tags=["catalog"])


@router.get("", response_model=CatalogResponse)
async def get_catalog(_user: dict = Depends(get_current_user)):
    return CatalogResponse(
        categories=list_categories(),
        intents=list_intents(),
        party_roles=list_party_roles(),
        requirement_topics=list_requirement_topics(),
    )


@router.post("/match-template", response_model=MatchTemplateResponse)
async def match_template(
    request: MatchTemplateRequest,
    _user: dict = Depends(get_current_user),
):
    matches = match_templates(
        category=request.category,
        intent=request.intent,
        contract_name=request.contract_name,
        limit=request.limit,
    )
    best = matches[0] if matches else None
    return MatchTemplateResponse(
        best_match=best,
        alternatives=matches[1:] if len(matches) > 1 else [],
        total=len(matches),
    )


@router.get("/party-roles", response_model=ContextualPartyRolesResponse)
async def get_party_roles(
    category: str | None = None,
    _user: dict = Depends(get_current_user),
):
    """Get party role options, optionally filtered by category."""
    roles = get_contextual_party_roles(category)
    return ContextualPartyRolesResponse(
        party_a_roles=roles.get("party_a_roles", []),
        party_b_roles=roles.get("party_b_roles", []),
    )


@router.get("/templates")
async def get_templates(_user: dict = Depends(get_current_user)):
    """Return sample template names for quick selection in the frontend."""
    templates = list_templates()
    return {"templates": templates}

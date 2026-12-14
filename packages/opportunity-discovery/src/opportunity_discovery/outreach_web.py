"""Outreach routes mounted behind the workspace app's request checks."""

import os
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ValidationError, ValidatorFunctionWrapHandler, field_validator
from student_workspace.applications import list_applications
from student_workspace.state import WorkspaceStateError

from . import outreach
from .board import list_workspace_board

PAGE_SIZE = 25


class MessageRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                # Validation may fail before the write guard and FastAPI would echo the input.
                raise HTTPException(
                    status_code=422, detail="Check the message fields and their length and try again."
                ) from None

        return handle


class LinkView(outreach.LinkKey):
    label: str | None


class CompanyInput(outreach.CompanyDetails):
    @field_validator("website", mode="wrap")
    @classmethod
    def validate_website(cls, value: object, handler: ValidatorFunctionWrapHandler) -> str:
        try:
            return cast(str, handler(value))
        except ValidationError:
            # FastAPI's default field errors include the full input, which may contain credentials.
            raise HTTPException(
                status_code=422, detail="Enter a full HTTP(S) company website URL of at most 500 characters."
            ) from None


class CompanySummary(outreach.CompanyFields):
    id: UUID


class CompaniesView(BaseModel):
    companies: list[CompanySummary]
    native_mail_client: bool


class CompanyView(CompanySummary):
    contacts: list[outreach.Contact]
    history: list[outreach.Message]
    links: list[LinkView]


class LinkOptions(BaseModel):
    items: list[LinkView]
    next_offset: int | None


def router(root: Path) -> APIRouter:
    api = APIRouter(prefix="/outreach")
    messages = APIRouter(route_class=MessageRoute)

    def view(company: outreach.Company) -> CompanyView:
        links = []
        for link in company.links:
            try:
                label = outreach.link_label(root, link)
            except WorkspaceStateError:
                label = None  # Keep the ID even if the owning section can no longer resolve it.
            links.append(LinkView(kind=link.kind, id=link.id, label=label))
        return CompanyView(**company.model_dump(exclude={"links"}), links=links)

    @api.get("")
    def companies() -> CompaniesView:
        return CompaniesView(
            native_mail_client=os.name == "nt",
            companies=[
                CompanySummary(**company.model_dump(include=set(CompanySummary.model_fields)))
                for company in outreach.load(root).companies
            ],
        )

    @api.get("/link-options")
    def link_options(
        kind: outreach.LinkKind,
        search: Annotated[str, Query(max_length=200)] = "",
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> LinkOptions:
        search = search.strip()
        if kind == "opportunity":
            page = list_workspace_board(
                root, view="all", search=search, offset=offset, limit=PAGE_SIZE, include_posting_details=True
            )
            return LinkOptions(
                items=[
                    LinkView(kind=kind, id=item["opportunity_id"], label=outreach.target_label(kind, item))
                    for item in page["items"]
                ],
                next_offset=page["next_offset"],
            )
        listing = list_applications(root)
        duplicates = {item["application_id"] for item in listing["duplicates"]}
        matches = []
        for item in listing["applications"]:
            identifier = item["application_id"]
            if identifier in duplicates:
                continue
            label = outreach.target_label(kind, item)
            if search.casefold() in f"{label} {identifier}".casefold():
                matches.append(LinkView(kind=kind, id=identifier, label=label))
        end = offset + PAGE_SIZE
        return LinkOptions(items=matches[offset:end], next_offset=end if end < len(matches) else None)

    @api.get("/{company_id}")
    def company(company_id: UUID) -> CompanyView:
        return view(outreach.load(root).company(company_id))

    @api.post("")
    def create(body: CompanyInput) -> CompanyView:
        return view(outreach.create_company(root, body))

    @api.post("/{company_id}")
    def edit(company_id: UUID, body: CompanyInput) -> CompanyView:
        return view(outreach.update_company(root, company_id, body))

    @api.post("/{company_id}/follow-up")
    def follow_up(company_id: UUID, body: outreach.FollowUpFields) -> CompanyView:
        return view(outreach.update_company(root, company_id, body))

    @api.post("/{company_id}/contacts")
    def add_contact(company_id: UUID, body: outreach.ContactFields) -> CompanyView:
        return view(outreach.update_contact(root, company_id, body))

    @api.post("/{company_id}/contacts/{contact_id}")
    def edit_contact(company_id: UUID, contact_id: UUID, body: outreach.ContactFields) -> CompanyView:
        return view(outreach.update_contact(root, company_id, body, contact_id))

    @messages.post("/{company_id}/contacts/{contact_id}/draft")
    def save_draft(company_id: UUID, contact_id: UUID, body: outreach.Draft) -> CompanyView:
        return view(outreach.save_draft(root, company_id, contact_id, body))

    @messages.post("/{company_id}/contacts/{contact_id}/open-draft")
    def open_draft(company_id: UUID, contact_id: UUID, body: outreach.ComposeInput) -> dict[str, bool]:
        try:
            outreach.open_draft(root, company_id, contact_id, body)
        except outreach.StaleRecipient as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"requested": True}

    @messages.post("/{company_id}/history")
    def record_message(company_id: UUID, body: outreach.MessageInput) -> CompanyView:
        return view(outreach.record_message(root, company_id, body))

    @messages.post("/{company_id}/history/{message_id}")
    def edit_message(company_id: UUID, message_id: UUID, body: outreach.MessageContent) -> CompanyView:
        return view(outreach.edit_message(root, company_id, message_id, body))

    @api.post("/{company_id}/links")
    def set_link(company_id: UUID, body: outreach.LinkChange) -> CompanyView:
        return view(outreach.set_link(root, company_id, body))

    api.include_router(messages)
    return api

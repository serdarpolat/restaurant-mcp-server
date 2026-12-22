from typing import Annotated

from fastapi import APIRouter, Body
from pydantic import Field

from pos_api.deps import SessionDep
from pos_api.schemas import DataStatus
from pos_api.services import demo_data

router = APIRouter(prefix="/data", tags=["data"])


@router.get("", response_model=DataStatus)
def data_status(session: SessionDep):
    """What the database holds and how old it is."""
    return demo_data.status(session)


@router.post("/regenerate", response_model=DataStatus)
def regenerate_data(
    session: SessionDep, days: Annotated[int, Field(ge=7, le=365), Body(embed=True)]
):
    """Replace ALL data with new demo data. Takes from a few seconds to a minute."""
    demo_data.regenerate(session.get_bind(), days)
    return demo_data.status(session)


@router.put("/auto-refresh", response_model=DataStatus)
def set_auto_refresh(session: SessionDep, enabled: Annotated[bool, Body(embed=True)]):
    """Whether old demo data is replaced when the project starts."""
    demo_data.set_auto_refresh(session, enabled)
    return demo_data.status(session)

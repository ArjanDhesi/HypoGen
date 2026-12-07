"""Pydantic schemas shared by the server and the agent CLI."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Paper(BaseModel):
    """A literature record. `key` is a stable identifier (doi:..., arxiv:..., s2:..., etc.)."""

    key: Optional[str] = None
    doi: Optional[str] = None
    title: str
    authors: list[str] = Field(default_factory=list)
    year: Optional[int] = None
    venue: Optional[str] = None
    abstract: Optional[str] = None
    url: Optional[str] = None
    source: Optional[str] = None
    cited_by: Optional[int] = None  # citation count at search time (not persisted)
    # How the paper relates to a hypothesis (only meaningful when attached to one)
    relevance: Optional[str] = None


class ExperimentalDesign(BaseModel):
    paradigm: str = ""
    subjects: str = ""  # species / preparation / in-silico model
    manipulations: str = ""
    recordings: str = ""
    analysis: str = ""
    controls: str = ""
    expected_results: str = ""
    falsification: str = ""


class HypothesisIn(BaseModel):
    title: str
    statement: str
    rationale: str = ""
    predictions: list[str] = Field(default_factory=list)
    experimental_design: ExperimentalDesign = Field(default_factory=ExperimentalDesign)
    computational_angle: str = ""
    novelty_check: str = ""
    risks: str = ""
    tags: list[str] = Field(default_factory=list)
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    kind: Literal["core", "exploratory"] = "core"
    parent_id: Optional[int] = None
    citations: list[Paper] = Field(default_factory=list)


class HypothesisBatch(BaseModel):
    round_id: Optional[int] = None
    hypotheses: list[HypothesisIn]
    papers_consulted: list[Paper] = Field(default_factory=list)


class FeedbackIn(BaseModel):
    rating: Optional[Literal[-1, 1]] = None
    text: str = ""


class HypothesisPatch(BaseModel):
    status: Literal["new", "liked", "disliked", "archived"]


class SteeringIn(BaseModel):
    kind: Literal["explore", "avoid", "pin", "method"] = "explore"
    text: str
    linked_hypothesis_id: Optional[int] = None


class SteeringPatch(BaseModel):
    active: Optional[bool] = None
    text: Optional[str] = None
    kind: Optional[Literal["explore", "avoid", "pin", "method"]] = None


class RoundIn(BaseModel):
    n_requested: int = Field(default=5, ge=1, le=20)
    note: str = ""
    exploratory_fraction: float = Field(default=0.3, ge=0, le=1)


class BriefIn(BaseModel):
    text: str


SourceRole = Literal["instructions", "context", "reference", "data"]


class SourceIn(BaseModel):
    path: str
    role: SourceRole = "reference"
    note: str = ""
    glob: str = ""  # optional filename patterns, e.g. "*.pdf, *.md"


class SourcePatch(BaseModel):
    active: Optional[bool] = None
    role: Optional[SourceRole] = None
    note: Optional[str] = None
    glob: Optional[str] = None

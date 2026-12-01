"""Inputs, review payloads and persisted values for the content graph."""

from typing import Literal

from typing_extensions import TypedDict

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ArticleLength(BaseModel):
    min_words: int = Field(default=800, ge=1)
    max_words: int = Field(default=1200, ge=1)

    @model_validator(mode="after")
    def check_range(self):
        if self.min_words > self.max_words:
            raise ValueError("min_words must be at most max_words")
        return self


class ClipContext(TypedDict):
    task_id: str
    clip_id: str
    title: str
    summary: str
    start_time: float
    end_time: float


class ReferenceAsset(TypedDict):
    asset_id: str
    title: str
    description: str
    tags: list[str]


class ProductionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    topic_direction: str = Field(min_length=1)
    topic_count: int = Field(default=5, ge=1)
    article_length: ArticleLength = Field(default_factory=ArticleLength)
    image_count: int = Field(default=3, ge=1)
    target_platform: str = "小红书"
    article_tone: str = ""
    context: list[ClipContext] = Field(default_factory=list)
    reference_assets: list[ReferenceAsset] = Field(default_factory=list, max_length=12)


class ReviewData(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    topic_round: int | None = None
    selected_topic_id: str | None = None
    article_version: int | None = None
    feedback: str = Field(default="", max_length=2000)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Literal["topic_review", "article_review"]
    action: Literal["approve", "reject"]
    data: ReviewData

    @model_validator(mode="after")
    def check_target(self):
        data = self.data
        if self.stage == "topic_review":
            if not data.topic_round or data.article_version is not None:
                raise ValueError("topic review requires a topic round")
            if self.action == "approve" and not data.selected_topic_id:
                raise ValueError("topic approval requires a candidate")
        elif (
            not data.article_version
            or data.topic_round is not None
            or data.selected_topic_id is not None
        ):
            raise ValueError("article review requires an article version")
        if self.action == "reject" and not data.feedback:
            raise ValueError("rejection requires feedback")
        return self


class Candidate(TypedDict):
    id: str
    title: str


class ImageItem(TypedDict, total=False):
    index: int
    visual_point: str
    status: Literal["completed", "failed"]
    asset_id: str
    error_stage: Literal["generation", "storage"]


class ContentProductionState(TypedDict, total=False):
    workflow_id: str
    request: dict
    entry: str
    topic_round: int
    topic_candidates: list[Candidate]
    selected_topic_id: str
    selected_topic: str
    topic_review_feedback: str
    topic_revision_count: int
    article_content: str
    article_version: int
    approved_article_version: int
    article_review_feedback: str
    article_revision_count: int
    visual_points: list[str]
    image_generation_items: list[ImageItem]
    status: str
    failed_node: str
    error: str
    node_metrics: list[dict]

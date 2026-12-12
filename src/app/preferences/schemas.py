from datetime import datetime
from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.preferences.domain import (
    Seniority,
    normalize_country,
    normalize_languages_list,
    normalize_salary_filter,
    normalize_seniority_list,
    normalize_stack_list,
    normalize_time_zone,
)
from app.preferences.errors import InvalidPreferences


class UserPreferencesUpdate(BaseModel):
    """HTTP request payload for replacing the authenticated user's preferences."""

    seniority: list[str] = Field(default_factory=list)
    stack: list[str] = Field(default_factory=list)
    time_zone: str | None = None
    min_salary: int | None = None
    min_salary_currency: str | None = None
    languages: list[str] = Field(default_factory=list)
    country: str | None = None

    @field_validator("seniority")
    @classmethod
    def _validate_seniority(cls, value: list[str]) -> list[str]:
        try:
            return [level.value for level in normalize_seniority_list(value)]
        except InvalidPreferences as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("stack")
    @classmethod
    def _validate_stack(cls, value: list[str]) -> list[str]:
        try:
            return normalize_stack_list(value)
        except InvalidPreferences as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("time_zone")
    @classmethod
    def _validate_time_zone(cls, value: str | None) -> str | None:
        try:
            return normalize_time_zone(value)
        except InvalidPreferences as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("min_salary", mode="before")
    @classmethod
    def _reject_bool_min_salary(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("min_salary must be an integer greater than or equal to 0.")
        return value

    @field_validator("languages")
    @classmethod
    def _validate_languages(cls, value: list[str]) -> list[str]:
        try:
            return normalize_languages_list(value)
        except InvalidPreferences as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("country")
    @classmethod
    def _validate_country(cls, value: str | None) -> str | None:
        try:
            return normalize_country(value)
        except InvalidPreferences as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _validate_salary_pair(self) -> Self:
        try:
            min_salary, currency = normalize_salary_filter(
                self.min_salary, self.min_salary_currency
            )
        except InvalidPreferences as exc:
            raise ValueError(str(exc)) from exc
        self.min_salary = min_salary
        self.min_salary_currency = currency
        return self


class UserPreferencesResponse(BaseModel):
    """Public HTTP representation of a user's job-search preferences."""

    seniority: list[Seniority]
    stack: list[str]
    time_zone: str | None
    min_salary: int | None
    min_salary_currency: str | None
    languages: list[str]
    country: str | None
    updated_at: datetime | None

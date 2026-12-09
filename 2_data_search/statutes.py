"""기준일에 시행 중인 법령 판본과 해당 판본의 조문."""
from __future__ import annotations

import re
from datetime import date
from typing import Literal, NamedTuple
from urllib.parse import quote
from xml.etree.ElementTree import Element

from pydantic import BaseModel

from .article_references import ARTICLE_PATTERN, article_parts
from .labor_terms import compact
from .law_api import BASE_URL, LawAPI, LawAPIError, api_date, field, rows

ArticleKey = tuple[int, int]


class ArticleSource(BaseModel):
    law: str
    article: str
    summary: str
    effective_date: str
    url: str
    verified: Literal["verified"] = "verified"


class Version(NamedTuple):
    name: str
    mst: str
    effective: date
    promulgated: str
    number: str

    def public_url(self, key: ArticleKey) -> str:
        effective = self.effective.strftime("%Y%m%d")
        if self.promulgated.isdecimal() and self.number.isdecimal():
            name = quote(self.name.replace(" ", ""), safe="")
            article = quote(article_label(key), safe="")
            return f"{BASE_URL}/법령/{name}/({effective},{self.number},{self.promulgated})/{article}"
        return f"{BASE_URL}/LSW/lsInfoP.do?lsiSeq={self.mst}&efYd={effective}"


def article_label(key: ArticleKey) -> str:
    number, branch = key
    return f"제{number}조" + (f"의{branch}" if branch else "")


def article_key(number: str, branch: str = "") -> ArticleKey | None:
    if number.isdecimal() and (not branch or branch.isdecimal()):
        # 지능형 검색은 조문번호를 조·가지번호가 합쳐진 6자리로도 제공한다.
        if len(number) == 6 and not int(branch or 0):
            return int(number[:4]), int(number[-2:])
        return int(number), int(branch or 0)
    match = ARTICLE_PATTERN.fullmatch(number)
    return article_parts(match) if match else None


def _version(api: LawAPI, name: str, as_of: date) -> Version | None:
    for page in range(1, 11):
        root = api.get(
            "eflaw", query=f'"{name}"', sort="efdes", page=page, display=100,
            efYd=f"00010101~{as_of:%Y%m%d}",
        )
        records = rows(root, "법령일련번호")
        versions = []
        for row in records:
            official_name = field(row, "법령명한글")
            alias = field(row, "법령약칭명")
            if compact(name) not in {compact(official_name), compact(alias)}:
                continue
            mst = field(row, "법령일련번호")
            effective = api_date(field(row, "시행일자"))
            promulgated = field(row, "공포일자")
            if not mst.isdecimal() or effective is None:
                raise LawAPIError("법제처 법령 목록의 일련번호나 시행일이 유효하지 않습니다.")
            # 이미 폐지된 법령은 기준일 이후 시행될 개정과 마찬가지로 본문에 사용하지 않는다.
            if effective <= as_of:
                versions.append((Version(official_name, mst, effective, promulgated, field(row, "공포번호")),
                                 field(row, "제개정구분명")))
        if versions:
            version, revision = max(versions, key=lambda item: (
                item[0].effective, item[0].promulgated, int(item[0].mst),
            ))
            return None if revision in {"폐지", "타법폐지"} else version
        total = field(root, "totalCnt")
        if total.isdecimal() and int(total) > page * 100:
            continue
        if records or total == "0" or root.tag == "empty":
            return None
        raise LawAPIError("법제처 법령 목록의 응답 형식이 유효하지 않습니다.")
    raise LawAPIError("기준일에 맞는 법령 판본을 검색 범위에서 찾지 못했습니다.")


def _body(row: Element) -> str:
    fields = {"조문내용", "항내용", "호내용", "목내용"}
    classes = ("항", "호", "목")
    pieces = []
    for child in row:
        if child.tag in fields:
            pieces.append("".join(child.itertext()).strip())
        elif child.tag in classes:
            pieces.append(_body(child))
    return "\n".join(piece for piece in pieces if piece)


def _format_article(row: Element, version: Version, as_of: date, paragraph: str) -> dict | None:
    key = article_key(field(row, "조문번호"), field(row, "조문가지번호"))
    if not key or field(row, "조문여부") not in {"", "Y", "조문"}:
        return None
    raw_date = field(row, "조문시행일자")
    effective = api_date(raw_date) if raw_date else version.effective
    if effective is None:
        raise LawAPIError("법제처 조문 응답의 시행일이 유효하지 않습니다.")
    if effective > as_of:
        return None
    body = row
    label = article_label(key)
    if paragraph:
        body = next((part for part in row.findall("항") if
                     compact(field(part, "항번호")).removeprefix("제").removesuffix("항").lstrip("0")
                     == paragraph.lstrip("0")), None)
        if body is None:
            return None
        label += f" 제{int(paragraph)}항"
    text = _body(body)
    if not text:
        return None
    summary = excerpt(text)
    source = ArticleSource(
        law=version.name, article=label, summary=summary, effective_date=effective.isoformat(),
        url=version.public_url(key),
    )
    return {**source.model_dump(), "title": field(row, "조문제목"), "text": text, "snippet": summary}


def law_articles(
    api: LawAPI, name: str, as_of: date, key: ArticleKey | None = None, paragraph: str = "",
) -> list[dict]:
    version = _version(api, name, as_of)
    if not version:
        return []
    params = {"JO": f"{key[0]:04d}{key[1]:02d}"} if key else {}
    root = api.get("eflaw", detail=True, MST=version.mst, efYd=version.effective.strftime("%Y%m%d"), **params)
    if root.tag == "empty":
        return []
    info = root.find("기본정보")
    if info is None or api_date(field(info, "시행일자")) != version.effective:
        raise LawAPIError("법제처 법령 본문에서 요청한 시행 판본을 확인할 수 없습니다.")
    records = list(root.iter("조문단위"))
    if not records and not key:
        raise LawAPIError("법제처 법령 본문에 조문이 없습니다.")
    results = []
    for row in records:
        if key and article_key(field(row, "조문번호"), field(row, "조문가지번호")) != key:
            continue
        result = _format_article(row, version, as_of, paragraph)
        if result:
            results.append(result)
    return results


def excerpt(text: str, limit: int = 240) -> str:
    text = " ".join(re.sub(r"<br\s*/?>", " ", text, flags=re.I).split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"

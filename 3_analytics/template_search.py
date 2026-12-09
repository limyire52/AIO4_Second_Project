"""공개 표준서식의 로컬 검색 Tool. Agent·법령 판단·답변 생성은 포함하지 않는다."""
import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError

REFERENCE = Path(__file__).with_name("reference")

# 검색어 표현을 공식 서식 표현으로 확장한다. 법률 결론이나 계산 규칙이 아니다.
TOPICS = {
    "임금": ("임금", "월급", "급여", "시급", "일급", "연봉", "돈", "지급일", "지급방법"),
    "소정근로시간": ("소정근로시간", "근로시간", "근무시간", "출퇴근", "출근시간", "퇴근시간"),
    "휴게": ("휴게", "휴식", "쉬는시간", "점심시간"),
    "연차유급휴가": ("연차", "휴가"),
    "근무일": ("근무일", "근로일", "근무요일", "일하는날"),
    "주휴일": ("주휴", "휴일", "쉬는날", "공휴일"),
    "상여금": ("상여", "보너스"),
    "그밖의수당": ("수당", "식대", "약정수당"),
    "사회보험": ("사회보험", "4대보험", "고용보험", "건강보험", "국민연금", "산재보험"),
    "근로계약서교부": ("교부", "사본", "계약서를받", "계약서받"),
    "근무장소": ("근무장소", "근무지", "일하는장소"),
    "업무의내용": ("업무내용", "담당업무", "업무의내용", "하는일"),
    "근로계약기간": ("계약기간", "근로기간", "계약종료"),
    "근로개시일": ("개시일", "입사일", "입사날짜"),
    "친권자": ("친권자", "후견인", "부모", "동의서", "미성년"),
    "초과근로": ("초과근로", "연장근로", "초과근무", "야근"),
}


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    query: str = Field(max_length=2000)
    template_id: str | None = None
    limit: int = Field(default=5, ge=1, le=10)


class Chunk(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    # catalog에서만 얻는 검색용 문맥. JSONL 모델 필드·원문은 변경하지 않는다.
    _section_number: str = PrivateAttr(default="")
    _section_title: str = PrivateAttr(default="")
    chunk_id: str
    document_id: str
    template_id: str
    title: str
    paragraph_start: int = Field(ge=1)
    paragraph_end: int = Field(ge=1)
    page: None = None  # HWP 파싱 결과에는 페이지 좌표가 없다.
    text: str = Field(min_length=1)
    source_url: str
    publication_date: str
    effective_date: str | None
    reference_kind: Literal["template"]
    legal_rule: Literal[False]


class Response(BaseModel):
    status: Literal["success", "empty", "missing_input", "error"]
    data: dict = Field(default_factory=dict)
    sources: list[dict] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    error: str | None = None


def _compact(text):
    return re.sub(r"[^가-힣a-z0-9]", "", unicodedata.normalize("NFKC", text).lower())


def _grams(text):
    compact = _compact(text)
    return Counter(compact[i:i+2] for i in range(len(compact)-1))


def _load_corpus():
    catalog = json.loads((REFERENCE / "contract_forms_catalog.json").read_text(encoding="utf-8"))
    assets = {asset["path"]: asset["sha256"] for asset in catalog["files"]}
    for name in ("general_contract_moel_2025.hwp", "contract_forms_moel_2025.txt", "template_chunks.jsonl"):
        if hashlib.sha256((REFERENCE / name).read_bytes()).hexdigest() != assets[name]:
            raise ValueError("공식 서식 자료의 해시 불일치")
    forms = {f["id"]: f for f in catalog["forms"]}
    lines = (REFERENCE / "contract_forms_moel_2025.txt").read_text(encoding="utf-8").splitlines()
    chunks = [Chunk.model_validate_json(line) for line in (REFERENCE / "template_chunks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if not chunks or len({c.chunk_id for c in chunks}) != len(chunks):
        raise ValueError("빈 원문 또는 중복 조각")
    for c in chunks:
        form = forms[c.template_id]
        if (c.document_id != catalog["reference_id"] or c.source_url != catalog["url"] or c.title != form["title"]
                or not form["paragraph_start"] <= c.paragraph_start <= c.paragraph_end <= form["paragraph_end"]
                or c.text != "\n".join(lines[c.paragraph_start-1:c.paragraph_end])):
            raise ValueError("원문·출처·문단 범위 불일치")
        sections = [section for section in form["sections"]
                    if c.paragraph_start <= section["paragraph"] <= c.paragraph_end]
        c._section_number = ", ".join(str(section["number"]) for section in sections)
        c._section_title = "; ".join(section["title"] for section in sections)
    return catalog, forms, chunks


def _rank(query, chunks):
    # 한국어 형태소 패키지 없이 글자 2개 조각을 사용한다. BM25와 표현 확장을 조합한다.
    topics = [term for term, aliases in TOPICS.items() if any(_compact(alias) in _compact(query) for alias in aliases)]
    qgrams = _grams(query)
    search_texts = [_compact(c._section_title) + " " + c.text for c in chunks]
    documents = [_grams(text) for text in search_texts]
    df = Counter(g for doc in documents for g in doc)
    average = sum(sum(doc.values()) for doc in documents) / len(documents)
    ranked = []
    for c, doc, text in zip(chunks, documents, search_texts):
        compact = _compact(text)
        terms = [term for term in topics if term in compact or any(_compact(alias) in compact for alias in TOPICS[term])]
        shared = set(qgrams) & set(doc)
        # 인식된 주제가 원문 또는 해당 범위의 catalog 절 제목에 있는 조각만 반환한다.
        if (topics and not terms) or (not topics and (len(shared) < 2 or len(shared)/max(1,len(qgrams)) < .25)):
            continue
        length = sum(doc.values())
        score = 0.0
        for gram in shared:
            idf = math.log(1 + (len(chunks)-df[gram]+.5)/(df[gram]+.5))
            freq = doc[gram]
            score += idf * freq * 2.2 / (freq + 1.2*(.25+.75*length/max(1,average)))
        score += 8 * len(terms)
        ranked.append((score, c, terms))
    return sorted(ranked, key=lambda item: (-item[0], item[1].chunk_id))


def search_standard_templates(query: str, template_id: str | None = None, limit: int = 5) -> dict:
    """M1이 호출하는 독립 Tool: 검색어·선택 서식 ID·개수 → 공통 5개 키."""
    try:
        request = Input(query=query, template_id=template_id, limit=limit)
    except ValidationError:
        return Response(status="error", error="query는 2000자 이하 문자열, template_id는 문자열, limit는 1~10 정수여야 합니다.").model_dump()
    if not request.query.strip() or not _compact(request.query):
        return Response(status="missing_input", missing_inputs=["query"], error=None).model_dump()
    try:
        catalog, forms, chunks = _load_corpus()
        if request.template_id is not None and request.template_id not in forms:
            return Response(status="error", data={"available_template_ids": list(forms)}, error="지원하지 않는 template_id입니다.").model_dump()
        selected = [c for c in chunks if request.template_id is None or c.template_id == request.template_id]
        ranked = _rank(request.query, selected) if selected else []
        matches = [dict(**c.model_dump(), score=round(score,6), matched_terms=terms,
                        section_number=c._section_number, section_title=c._section_title)
                   for score,c,terms in ranked[:request.limit]]
        references = [{"document_id": catalog["reference_id"], "title": "고용노동부 2025 표준근로계약서 모음",
                       "url": catalog["url"], "publication_date": catalog["publication_date"],
                       "retrieved_on": catalog["retrieved_on"], "effective_date": None, "reference_kind": "template"}] if matches else []
        data = dict(matches=matches, references=references, retrieval_method="local_bm25_character_bigrams_with_aliases",
                    corpus_id=catalog["reference_id"], total_candidates=len(selected), template_filter=request.template_id,
                    legal_judgment_performed=False, generation_performed=False,
                    warnings=["서식 검색 점수는 정확도·법적 적용 확률이 아닙니다.",
                              "검색된 참고 서식은 법령이 아닙니다. 법령 매칭·계산 대상 결정·검증은 담당 Agent에서 수행합니다.",
                              "검색 미발견은 문서의 누락·법적 의무 부재를 의미하지 않습니다."])
        return Response(status="success" if matches else "empty", data=data).model_dump()
    except (OSError, ValueError, KeyError, TypeError):
        return Response(status="error", error="서식 검색 자료를 읽거나 검증하지 못했습니다. reference의 원문·목록·해시를 확인하세요.").model_dump()


def main():
    parser = argparse.ArgumentParser(description="M3 공식 표준서식 로컬 검색")
    parser.add_argument("query")
    parser.add_argument("--template-id", default=None)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    result = search_standard_templates(args.query, args.template_id, args.limit)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["status"] == "error")


if __name__ == "__main__":
    raise SystemExit(main())

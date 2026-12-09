"""선택적 로컬 Granite Docling V2 어댑터. Agent나 외부 추론 API가 아니다."""
import logging
import os
from contextlib import closing
from functools import lru_cache
from pathlib import Path

MODEL_ID = "ibm-granite/granite-docling-v2-2b"
MAX_NEW_TOKENS = 16384
logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _engine(model_dir, device):
    # 가중치·프로세서는 이미 내려받은 로컬 경로만 허용한다.
    import torch
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if not Path(model_dir).is_dir() or device not in {"cpu", "cuda"}:
        raise ValueError("로컬 모델 폴더와 cpu/cuda 장치를 확인하세요.")
    if device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA GPU를 사용할 수 없습니다.")
    dtype = torch.bfloat16 if device == "cuda" else torch.float32
    processor = AutoProcessor.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False)
    model = AutoModelForImageTextToText.from_pretrained(
        model_dir, dtype=dtype, local_files_only=True, trust_remote_code=False).to(device).eval()
    return processor, model, dtype


def _document_text(document):
    """추론 문서의 읽기 순서·표 행을 추출하고 위치에는 원문 텍스트를 복제하지 않는다."""
    from docling_core.types.doc import TableItem, TextItem

    lines, elements = [], []
    for item, _ in document.iterate_items():
        if not isinstance(item, (TextItem, TableItem)):
            continue
        element = {"order":len(elements)+1, "kind":"table" if isinstance(item,TableItem) else "text"}
        element["boxes"] = [p.bbox.model_dump(mode="json") for p in item.prov]
        if isinstance(item, TableItem):
            rows = {}
            for cell in item.data.table_cells:
                rows.setdefault(cell.start_row_offset_idx, []).append(cell)
            for row in sorted(rows):
                cells = sorted(rows[row], key=lambda c:c.start_col_offset_idx)
                lines.append(" : ".join(c.text for c in cells))
            element.update(rows=item.data.num_rows, columns=item.data.num_cols)
            element["cells"] = [{"row":c.start_row_offset_idx,"column":c.start_col_offset_idx,
                "row_span":getattr(c,"row_span",1),"column_span":getattr(c,"col_span",1),
                "bbox":c.bbox.model_dump(mode="json") if getattr(c,"bbox",None) is not None else None}
                for c in item.data.table_cells]
        else:
            lines.append(item.text)
        elements.append(element)
    return "\n".join(lines), elements


def recognize(image):
    import torch
    from docling_core.transforms.deserializer.doclang import DocLangDocDeserializer

    model_dir = os.environ.get("M3_GRANITE_MODEL_DIR", "")
    if not model_dir:
        raise ValueError("M3_GRANITE_MODEL_DIR에 로컬 모델 폴더를 지정하세요.")
    device = os.environ.get("M3_GRANITE_DEVICE", "cpu")
    processor, model, dtype = _engine(model_dir,device)
    messages = [{"role":"user", "content":[{"type":"image", "image":image}, {"type":"text", "text":"<doclang>"}]}]
    inputs = processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=True,
                                          return_dict=True, return_tensors="pt").to(model.device, dtype=dtype)
    with torch.inference_mode():
        output = model.generate(**inputs, max_new_tokens=MAX_NEW_TOKENS, do_sample=False)
    tokens = output[0, inputs["input_ids"].shape[1]:]
    if len(tokens) >= MAX_NEW_TOKENS:
        raise ValueError("모델 출력이 길이 제한에 도달했습니다. 페이지를 나눠 확인하세요.")
    doclang = processor.decode(tokens, skip_special_tokens=False)
    if processor.tokenizer.eos_token:
        doclang = doclang.removesuffix(processor.tokenizer.eos_token)
    if not doclang.strip().endswith("</doclang>"):
        raise ValueError("완결된 DocLang 결과가 아닙니다.")
    document = DocLangDocDeserializer().deserialize_str(doclang)
    return _document_text(document)


def read_image(path):
    from PIL import Image, ImageOps

    with Image.open(path) as source, ImageOps.exif_transpose(source) as oriented:
        with oriented.convert("RGBA") as rgba, Image.new("RGB", rgba.size, "white") as image:
            image.paste(rgba, mask=rgba.getchannel("A"))
            image.thumbnail((3000,3000),Image.Resampling.LANCZOS)
            text, elements = recognize(image)
    return [text],["ocr"],[],"image","image",[{"page":1,"kind":"image","elements":elements}],"granite_docling"


def read_pdf(path, pages=None):
    import pypdfium2 as pdfium

    texts, failures, locations = [], [], []
    with pdfium.PdfDocument(str(path)) as pdf:
        selected=list(range(1,len(pdf)+1)) if pages is None else pages
        if not selected or any(type(p) is not int or not 1<=p<=len(pdf) for p in selected):
            raise ValueError('분석할 PDF 쪽 번호를 확인하세요.')
        for page_number in selected:
            number=page_number-1
            text, elements = "", []
            try:
                with closing(pdf[number]) as page:
                    scale=min(144/72,3000/max(page.get_size()))
                    with closing(page.render(scale=scale)) as bitmap, bitmap.to_pil().convert("RGB") as image:
                        text, elements=recognize(image)
            except Exception as exc:
                logger.warning("Granite 페이지 분석 실패: page=%d type=%s",number+1,type(exc).__name__)
                failures.append(f"{number+1}쪽 Granite 분석 실패: 선택 의존성·모델 폴더·장치·출력 상태 확인 필요")
            texts.append(text)
            locations.append({"page":number+1,"kind":"pdf_page","elements":elements})
    return texts,["ocr"]*len(texts),failures,"pdf","pdf_page",locations,"granite_docling"

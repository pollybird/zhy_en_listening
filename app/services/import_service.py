"""听力原文与题目的批量导入服务（Excel .xlsx）。

模板采用双工作表结构：
  - 「原文」表：每行一个听力原文，含 原文编号 / 听力原文 / 学段 / 难度 / 大题说明 / 备注
  - 「题目」表：每行一道题，通过 原文编号 关联到「原文」表；含 题干 / 四个选项 /
    正确答案 / 分值 / 解析 / 启用

其中「原文编号」只是本次导入文件内部的关联键（如 1、2、3），与数据库自增 id 无关。
"""
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

from ..extensions import db
from ..models import ListeningText, ListeningQuestion, AudioStatus, QuestionType
from .audio_service import compute_hash, enqueue_audio_generation


# 工作表名与列头（列顺序即模板列顺序）
SHEET_TEXT = "原文"
SHEET_QUESTION = "题目"

TEXT_HEADERS = ["原文编号", "听力原文", "学段", "难度", "大题说明", "备注"]
QUESTION_HEADERS = [
    "原文编号", "题干", "选项A", "选项B", "选项C", "选项D",
    "正确答案", "分值", "解析", "启用",
]

VALID_GRADES = {"初中", "高中", "大学四级", "大学六级", "专业四级", "专业八级"}
# 学段/难度下拉的展示顺序（模板中的有效性校验用）
GRADE_OPTIONS = ["初中", "高中", "大学四级", "大学六级", "专业四级", "专业八级"]
DIFFICULTY_OPTIONS = ["简单", "中等", "困难"]
# 中文/英文难度写法都接受，统一映射为内部值
DIFFICULTY_MAP = {
    "简单": "easy", "中等": "medium", "困难": "hard",
    "easy": "easy", "medium": "medium", "hard": "hard",
}

# 模板中有效性校验覆盖的数据行数（表头下方 2 ~ 1+N 行）
VALIDATION_ROWS = 500


def build_template() -> BytesIO:
    """生成导入模板 .xlsx（含两个数据表 + 一个填写说明表），返回字节流。"""
    wb = Workbook()

    # --- 原文表 ---
    ws_text = wb.active
    ws_text.title = SHEET_TEXT
    ws_text.append(TEXT_HEADERS)
    ws_text.append([1, "Attention please. The library will be closed this Saturday.",
                    "初中", "简单", "", "单人短文示例"])
    ws_text.append([2, "【A】May I see your passport? 【B】Sure, here you are.",
                    "高中", "中等", "", "多人对话示例（【A】男声、【B】女声）"])

    # --- 题目表 ---
    ws_q = wb.create_sheet(SHEET_QUESTION)
    ws_q.append(QUESTION_HEADERS)
    ws_q.append([1, "When will the library be closed?",
                 "This Friday", "This Saturday", "This Sunday", "Next Monday",
                 "B", 5, "原文提到 closed this Saturday。", "是"])
    ws_q.append([2, "", "None", "One suitcase", "Two bags", "Three bags",
                 "B", 5, "题干可留空：问题在录音中。", "是"])
    ws_q.append([2, "What does the officer check?",
                 "Passport", "Ticket", "Luggage", "Boarding pass",
                 "A", 5, "同一原文编号=一对多。", "是"])

    # --- 填写说明表 ---
    ws_help = wb.create_sheet("填写说明")
    for line in _help_lines():
        ws_help.append([line])

    # --- 有效性校验（下拉/引用），降低填写出错概率 ---
    _add_validations(ws_text, ws_q)

    _autofit(ws_text)
    _autofit(ws_q)

    bio = BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio


def _add_validations(ws_text, ws_q):
    """为模板添加单元格有效性校验。

    - 原文表「学段」「难度」列：仅能从固定选项下拉选择；
    - 题目表「原文编号」列：仅能选择原文表 A 列中已存在的编号（跨表引用）。
    末尾都留出足够行数，方便教师往下继续填写时校验仍然生效。
    """
    last = 1 + VALIDATION_ROWS  # 数据行 2 ~ last

    # 原文表：学段（C 列）
    dv_grade = DataValidation(
        type="list", formula1='"%s"' % ",".join(GRADE_OPTIONS),
        allow_blank=True, showErrorMessage=True, showInputMessage=True,
    )
    dv_grade.error = "学段只能选择：" + " / ".join(GRADE_OPTIONS)
    dv_grade.errorTitle = "学段无效"
    dv_grade.prompt = "从下拉列表选择学段（可留空）"
    dv_grade.promptTitle = "学段"
    ws_text.add_data_validation(dv_grade)
    dv_grade.add(f"C2:C{last}")

    # 原文表：难度（D 列）
    dv_diff = DataValidation(
        type="list", formula1='"%s"' % ",".join(DIFFICULTY_OPTIONS),
        allow_blank=True, showErrorMessage=True, showInputMessage=True,
    )
    dv_diff.error = "难度只能选择：" + " / ".join(DIFFICULTY_OPTIONS)
    dv_diff.errorTitle = "难度无效"
    dv_diff.prompt = "从下拉列表选择难度（留空默认中等）"
    dv_diff.promptTitle = "难度"
    ws_text.add_data_validation(dv_diff)
    dv_diff.add(f"D2:D{last}")

    # 题目表：原文编号（A 列）强关联原文表 A 列已存在的编号
    dv_seq = DataValidation(
        type="list", formula1=f"={SHEET_TEXT}!$A$2:$A${last}",
        allow_blank=False, showErrorMessage=True, showInputMessage=True,
    )
    dv_seq.error = "原文编号必须是「原文」表 A 列中已存在的编号"
    dv_seq.errorTitle = "原文编号无效"
    dv_seq.prompt = "只能选择「原文」表中已填写的原文编号"
    dv_seq.promptTitle = "原文编号"
    ws_q.add_data_validation(dv_seq)
    dv_seq.add(f"A2:A{last}")


def _help_lines():
    return [
        "填写说明：",
        "1. 请在「原文」和「题目」两个工作表中填写数据，勿改动表头（第一行）。",
        "2. 「原文编号」是本文件内部的关联键（如 1、2、3），用于把题目关联到对应原文；",
        "   与系统数据库编号无关，导入后系统会自动分配真实编号。",
        "3. 同一个「原文编号」下有多道题即为「一对多」题型，共用同一段音频。",
        "4. 听力原文中多人对话用【A】【B】标记不同说话人：【A】固定男声、【B】固定女声，",
        "   与书写先后顺序无关。单人短文可不加标记。",
        "5. 「原文」表的「学段」「难度」两列已内置下拉选项，请点击单元格右侧箭头选择：",
        "   学段：初中 / 高中 / 大学四级 / 大学六级 / 专业四级 / 专业八级（可留空）；",
        "   难度：简单 / 中等 / 困难（留空默认中等）。",
        "6. 「题目」表的「原文编号」列只能选择「原文」表 A 列中已填写的编号（下拉选择），",
        "   请先在「原文」表填好原文编号，再到「题目」表关联。",
        "7. 「正确答案」填 A / B / C / D（必填）。",
        "8. 题干可留空（表示问题在录音中，仅提供选项）。",
        "9. 「启用」填 是/否（或 true/false，留空默认启用）。",
        "10. 「大题说明」为选填的纯文本说明；如需表格/图片富文本，请导入后在后台编辑。",
    ]


def _autofit(ws):
    """按内容长度粗略设置列宽，方便教师阅读。"""
    for col in ws.columns:
        max_len = 0
        letter = col[0].column_letter
        for cell in col:
            v = cell.value
            if v is not None:
                max_len = max(max_len, len(str(v)))
        ws.column_dimensions[letter].width = min(max(max_len + 2, 10), 60)


def _s(v):
    """单元格取值转为去空白字符串；None -> ''。"""
    if v is None:
        return ""
    return str(v).strip()


def _bool(v, default=True):
    s = _s(v).lower()
    if s == "":
        return default
    return s in ("是", "true", "1", "on", "yes", "y", "启用")


def _read_rows(ws, headers):
    """读取工作表数据行，按表头映射为 dict 列表；跳过完全空行。

    表头以模板固定顺序为准（不依赖用户是否改动表头文字），按列索引取值。
    """
    rows = []
    for r_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if row is None:
            continue
        # 全空行跳过
        if all(_s(c) == "" for c in row):
            continue
        rec = {"_row": r_idx}
        for i, key in enumerate(headers):
            rec[key] = row[i] if i < len(row) else None
        rows.append(rec)
    return rows


def parse_and_import(file_stream, creator_id=None):
    """解析上传的 .xlsx 并写入数据库。

    返回 (ok: bool, result: dict)。result 含 msg / errors / warnings /
    texts_created / questions_created。成功后对每个新原文触发音频生成。
    """
    try:
        wb = load_workbook(file_stream, data_only=True, read_only=True)
    except Exception:  # noqa: BLE001
        return False, {"msg": "无法读取文件，请确认是有效的 .xlsx 模板", "errors": []}

    if SHEET_TEXT not in wb.sheetnames or SHEET_QUESTION not in wb.sheetnames:
        return False, {
            "msg": f"模板缺少工作表，需同时包含「{SHEET_TEXT}」和「{SHEET_QUESTION}」",
            "errors": [],
        }

    text_rows = _read_rows(wb[SHEET_TEXT], TEXT_HEADERS)
    q_rows = _read_rows(wb[SHEET_QUESTION], QUESTION_HEADERS)

    errors = []
    warnings = []

    if not text_rows:
        return False, {"msg": "「原文」表没有可导入的数据行", "errors": []}

    # 1) 校验并归集原文（按「原文编号」建立映射）
    seq_to_text = {}  # 文件内编号 -> 组装后的原文属性 dict
    for rec in text_rows:
        row = rec["_row"]
        seq = _s(rec["原文编号"])
        content = _s(rec["听力原文"])
        if seq == "":
            errors.append(f"原文表第 {row} 行：缺少「原文编号」")
            continue
        if content == "":
            errors.append(f"原文表第 {row} 行（编号 {seq}）：听力原文不能为空")
            continue
        if seq in seq_to_text:
            errors.append(f"原文表第 {row} 行：「原文编号」{seq} 重复")
            continue

        grade = _s(rec["学段"]) or None
        if grade and grade not in VALID_GRADES:
            warnings.append(f"原文编号 {seq}：学段「{grade}」不在可选范围，已置空")
            grade = None
        diff_raw = _s(rec["难度"]).lower()
        difficulty = DIFFICULTY_MAP.get(diff_raw, "medium")

        seq_to_text[seq] = {
            "content": content,
            "grade": grade,
            "difficulty": difficulty,
            "instruction": _s(rec["大题说明"]) or None,
            "remark": _s(rec["备注"]) or None,
            "questions": [],
        }

    # 2) 校验并归集题目（关联到原文编号）
    for rec in q_rows:
        row = rec["_row"]
        seq = _s(rec["原文编号"])
        if seq == "":
            errors.append(f"题目表第 {row} 行：缺少「原文编号」")
            continue
        if seq not in seq_to_text:
            errors.append(f"题目表第 {row} 行：「原文编号」{seq} 在原文表中不存在")
            continue
        correct = _s(rec["正确答案"]).upper()
        if correct not in ("A", "B", "C", "D"):
            errors.append(f"题目表第 {row} 行（编号 {seq}）：正确答案必须为 A/B/C/D")
            continue
        try:
            score = int(float(_s(rec["分值"]))) if _s(rec["分值"]) else 5
        except ValueError:
            score = 5
            warnings.append(f"题目表第 {row} 行：分值非数字，已按 5 分处理")

        seq_to_text[seq]["questions"].append({
            "stem": _s(rec["题干"]) or None,
            "option_a_text": _s(rec["选项A"]) or None,
            "option_b_text": _s(rec["选项B"]) or None,
            "option_c_text": _s(rec["选项C"]) or None,
            "option_d_text": _s(rec["选项D"]) or None,
            "correct_answer": correct,
            "score": score,
            "analysis": _s(rec["解析"]) or None,
            "enabled": _bool(rec["启用"], default=True),
        })

    # 原文没有任何题目时给出提示（仍允许导入原文本身）
    for seq, t in seq_to_text.items():
        if not t["questions"]:
            warnings.append(f"原文编号 {seq}：没有任何题目，仅导入原文")

    if errors:
        return False, {
            "msg": f"校验未通过，共 {len(errors)} 处问题，请修正后重新导入",
            "errors": errors,
            "warnings": warnings,
        }

    # 3) 写库（事务）：先建原文，再建题目；成功后逐个触发音频生成
    created_text_ids = []
    texts_created = 0
    questions_created = 0
    try:
        for seq, t in seq_to_text.items():
            text = ListeningText(
                content=t["content"],
                instruction=t["instruction"],
                difficulty=t["difficulty"],
                grade=t["grade"],
                remark=t["remark"],
                content_hash=compute_hash(t["content"]),
                audio_status=AudioStatus.PENDING,
                creator_id=creator_id,
            )
            db.session.add(text)
            db.session.flush()  # 拿到 text.id
            texts_created += 1
            created_text_ids.append(text.id)

            qtype = (QuestionType.ONE_TO_MANY
                     if len(t["questions"]) >= 2 else QuestionType.ONE_TO_ONE)
            for idx, q in enumerate(t["questions"]):
                db.session.add(ListeningQuestion(
                    text_id=text.id,
                    stem=q["stem"],
                    option_a_text=q["option_a_text"],
                    option_b_text=q["option_b_text"],
                    option_c_text=q["option_c_text"],
                    option_d_text=q["option_d_text"],
                    correct_answer=q["correct_answer"],
                    analysis=q["analysis"],
                    score=q["score"],
                    sort_order=idx,
                    enabled=q["enabled"],
                    q_type=qtype,
                    creator_id=creator_id,
                ))
                questions_created += 1
        db.session.commit()
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        return False, {"msg": f"写入数据库失败：{exc.__class__.__name__}", "errors": []}

    # 提交成功后再触发音频（避免任务读到未提交数据）
    for tid in created_text_ids:
        enqueue_audio_generation(tid)

    return True, {
        "msg": "导入成功",
        "texts_created": texts_created,
        "questions_created": questions_created,
        "warnings": warnings,
    }

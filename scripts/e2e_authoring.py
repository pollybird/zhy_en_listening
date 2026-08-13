"""端到端验证三项作者端改动：
1. 题干可空：创建/更新仅有选项的题目成功。
2. 大题说明富文本：原文保存 instruction 并回显；CKEditor 图片上传返回可访问 URL。
3. 音频试听：原文音频成功后 /media/audio/<path> 可访问。
4. 学生端：空题干题目 practice 接口返回 stem=None，instruction 透传。

用法：venv/bin/python scripts/e2e_authoring.py
依赖运行中的服务（默认 http://127.0.0.1:5000）。
"""
import io
import json
import sys
import urllib.request
import urllib.error
from http.cookiejar import CookieJar

BASE = "http://127.0.0.1:5000"


def make_client():
    cj = CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def req(opener, method, path, body=None, raw=None, headers=None):
    data = None
    h = dict(headers or {})
    h.setdefault("X-Requested-With", "XMLHttpRequest")
    if raw is not None:
        data = raw
    elif body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        resp = opener.open(r)
        return resp.getcode(), resp.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def multipart(fields, files):
    """构造 multipart/form-data 请求体。files: {name:(filename,bytes,ctype)}"""
    boundary = "----e2eBoundary1234567890"
    buf = io.BytesIO()
    for k, v in fields.items():
        buf.write(f"--{boundary}\r\n".encode())
        buf.write(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
        buf.write(f"{v}\r\n".encode())
    for k, (fn, content, ctype) in files.items():
        buf.write(f"--{boundary}\r\n".encode())
        buf.write(f'Content-Disposition: form-data; name="{k}"; filename="{fn}"\r\n'.encode())
        buf.write(f"Content-Type: {ctype}\r\n\r\n".encode())
        buf.write(content)
        buf.write(b"\r\n")
    buf.write(f"--{boundary}--\r\n".encode())
    return buf.getvalue(), f"multipart/form-data; boundary={boundary}"


PASS = 0
FAIL = 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  \u2713 " + name)
    else:
        FAIL += 1
        print("  \u2717 " + name)


# 1x1 PNG
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000154a24f5f0000000049454e44ae426082"
)


def main():
    teacher = make_client()
    student = make_client()

    print("== 1. 教师登录 ==")
    code, body = req(teacher, "POST", "/api/auth/teacher_login",
                     {"username": "teacher", "password": "teacher123"})
    check("教师登录 code=0", code == 200 and json.loads(body)["code"] == 0)

    print("== 2. 创建带『大题说明』(富文本表格) 的原文 ==")
    instruction = '<p>请听录音，完成下表。</p><table><tbody><tr><td>Name</td><td>?</td></tr></tbody></table>'
    code, body = req(teacher, "POST", "/teacher/api/texts", {
        "title": "E2E-作者端改动",
        "content": "Listen carefully and fill in the blanks.",
        "instruction": instruction,
        "difficulty": "medium", "grade": "高中",
    })
    d = json.loads(body)
    check("创建原文 code=0", code == 200 and d["code"] == 0)
    text_id = d["data"]["id"]
    check("返回体含 instruction", d["data"].get("instruction") == instruction)

    print("== 3. 编辑回显 instruction ==")
    code, body = req(teacher, "GET", f"/teacher/api/texts/{text_id}")
    d = json.loads(body)
    check("GET 原文回显 instruction 一致", d["data"].get("instruction") == instruction)

    print("== 4. 更新 instruction ==")
    new_instr = '<p>Updated instruction.</p>'
    code, body = req(teacher, "PUT", f"/teacher/api/texts/{text_id}",
                     {"instruction": new_instr})
    check("更新 instruction code=0", json.loads(body)["code"] == 0)
    code, body = req(teacher, "GET", f"/teacher/api/texts/{text_id}")
    check("更新后回显新 instruction", json.loads(body)["data"]["instruction"] == new_instr)

    print("== 5. 题干可空：创建仅有选项的题目 ==")
    code, body = req(teacher, "POST", f"/teacher/api/texts/{text_id}/questions", {
        "stem": "", "correct_answer": "B",
        "option_a_text": "Apple", "option_b_text": "Banana",
        "option_c_text": "Cat", "option_d_text": "Dog",
    })
    d = json.loads(body)
    check("创建空题干题目 code=0", code == 200 and d["code"] == 0)
    check("空题干存储为 null", d["data"].get("stem") in (None, ""))
    qid_empty = d["data"]["id"]

    # 再建一题正常题干（凑够≥2 变一对多，验证共用说明场景）
    req(teacher, "POST", f"/teacher/api/texts/{text_id}/questions", {
        "stem": "What fruit is mentioned?", "correct_answer": "A",
        "option_a_text": "Apple", "option_b_text": "Pear",
    })

    print("== 6. 更新题目：把题干清空 ==")
    code, body = req(teacher, "PUT", f"/teacher/api/questions/{qid_empty}", {"stem": ""})
    check("清空题干 code=0", json.loads(body)["code"] == 0)

    print("== 7. 缺正确答案应被拒 ==")
    code, body = req(teacher, "POST", f"/teacher/api/texts/{text_id}/questions",
                     {"stem": "no answer", "correct_answer": ""})
    check("缺正确答案返回 code=1/400", json.loads(body)["code"] == 1)

    print("== 8. CKEditor 图片上传接口 ==")
    raw, ctype = multipart({}, {"upload": ("t.png", PNG, "image/png")})
    code, body = req(teacher, "POST", "/teacher/api/ckeditor/upload",
                     raw=raw, headers={"Content-Type": ctype})
    d = json.loads(body)
    url = d.get("url")
    check("上传返回 url", code == 200 and isinstance(url, str) and url.startswith("/media/upload/"))
    if url:
        code, _ = req(teacher, "GET", url)
        check("上传的图片可访问(200)", code == 200)

    print("== 9. 音频试听：等待/检查音频状态 ==")
    code, body = req(teacher, "GET", f"/teacher/api/texts/{text_id}/audio_status")
    st = json.loads(body)["data"]["status"]
    print("     当前音频状态:", st)
    # 找一个已成功的原文验证试听 URL 可播放
    code, body = req(teacher, "GET", "/teacher/api/texts")
    texts = json.loads(body)["data"]
    success = [t for t in texts if t["audio_status"] == "success" and t.get("audio_path")]
    if success:
        ap = success[0]["audio_path"]
        code, _ = req(teacher, "GET", f"/media/audio/{ap}")
        check(f"已成功音频可试听 200 (text {success[0]['id']})", code == 200)
    else:
        print("     （暂无 success 音频，跳过试听 200 校验）")

    print("== 10. 学生端 practice：空题干 + instruction 透传 ==")
    req(student, "POST", "/api/auth/wechat_mock",
        {"openid": "e2e_author_stu", "nickname": "作者端测试生"})
    code, body = req(student, "GET", f"/student/api/practice/{text_id}")
    d = json.loads(body)
    if d.get("code") == 0:
        stems = [q.get("stem") for q in d["data"]["questions"]]
        check("练习返回含空题干题目(stem=None)", any(s in (None, "") for s in stems))
        check("练习透传 instruction", d["data"]["text"].get("instruction") == new_instr)
    else:
        print("     practice 返回:", d.get("msg"))
        check("练习接口可用", False)

    print(f"\n=== 结果：{PASS} 通过 / {FAIL} 失败 ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()

"""对话角色标记解析：将带【A】【B】标记的原文解析为分段列表。

规则（对应需求 3.2.2）：
- 单人模式：无角色标记，全文使用默认音色。
- 多人对话模式：使用【A】文本 / 【B】文本 区分说话人，不同角色分配不同音色。
- 容错：未标记内容使用主音色；重复角色复用相同音色；空内容/异常标记自动过滤。

同时兼容英文中括号 [A] 与全角中括号 【A】。
"""
import re

# 匹配行内/段内的角色标记：【A】 或 [A]，角色名允许字母数字与少量符号
ROLE_PATTERN = re.compile(r"[【\[]\s*([A-Za-z0-9\u4e00-\u9fa5_]{1,12})\s*[】\]]")


def parse_segments(content: str):
    """将原文解析为 [(role, text), ...]。

    role 为 None 表示无标记文本（使用主音色）。
    返回时会过滤掉空文本片段。
    """
    if not content:
        return []

    segments = []
    last_end = 0
    current_role = None

    for m in ROLE_PATTERN.finditer(content):
        # 标记之前、属于上一个角色的文本
        pre_text = content[last_end:m.start()].strip()
        if pre_text:
            segments.append((current_role, pre_text))
        current_role = m.group(1).strip()
        last_end = m.end()

    tail = content[last_end:].strip()
    if tail:
        segments.append((current_role, tail))

    # 若整体没有任何角色标记，parse 结果角色均为 None => 单人模式
    return segments


def has_roles(content: str) -> bool:
    """是否包含有效角色标记（多人对话模式）。"""
    return bool(ROLE_PATTERN.search(content or ""))


def assign_voices(segments, default_voice, role_voices,
                  role_gender=None, male_voice=None, female_voice=None):
    """为每个分段分配 Edge-TTS 音色，保证同一角色音色一致。

    优先级：
    1. 若角色标记命中 ``role_gender`` 映射（如 A/C=男、B/D=女），则固定使用
       ``male_voice`` / ``female_voice``，与角色出场顺序无关。
    2. 否则回退到按出场顺序循环分配 ``role_voices``（兼容旧行为）。
    3. 无标记文本（role 为 None）使用 ``default_voice``。

    返回 [(voice, text), ...]。
    """
    role_gender = role_gender or {}
    male_voice = male_voice or default_voice
    female_voice = female_voice or default_voice
    role_map = {}
    voice_cycle = list(role_voices) or [default_voice]
    assigned = []
    idx = 0
    for role, text in segments:
        if role is None:
            voice = default_voice
        else:
            key = role.strip().lower()
            if key not in role_map:
                gender = role_gender.get(key)
                if gender == "male":
                    role_map[key] = male_voice
                elif gender == "female":
                    role_map[key] = female_voice
                else:
                    # 未在性别映射中的角色：仍按出场顺序循环分配
                    role_map[key] = voice_cycle[idx % len(voice_cycle)]
                    idx += 1
            voice = role_map[key]
        assigned.append((voice, text))
    return assigned

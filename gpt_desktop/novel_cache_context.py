"""Provider-neutral cache context sections for the isolated novel candidate.

The novel workflow keeps one logical context, but each protocol serializes the
stable and dynamic portions differently.  This module deliberately does not
send provider-specific cache extensions; it only preserves an exact stable
prefix and exposes diagnostics for the request builder.
"""

from __future__ import annotations

import hashlib
import re


CACHE_CONTEXT_SCHEMA_VERSION = "novel-cache-context-v3"

# The shared preflight gate deliberately uses one provider-neutral unit.
# Provider-reported token usage remains available as post-request diagnostics,
# but it is never used to estimate or admit a request before transport.
NOVEL_AI_CONTEXT_LIMIT = 256000  # characters
CACHE_STABLE_END_MARKER = "【缓存稳定资料结束】"
CACHE_STABLE_START_MARKER = "【缓存固定资料】"
CACHE_DYNAMIC_START_MARKER = "【本轮动态资料】"


class CacheContext(str):
    """String-compatible context with transport-only cache sections.

    The visible string remains in the workflow's original order.  Protocol
    adapters can still read the stable and dynamic sections without exposing
    cache bookkeeping markers to the model or older callers.
    """

    def __new__(cls, visible_value, stable_value, dynamic_value, source_sizes=None):
        instance = str.__new__(cls, str(visible_value or ""))
        instance._cache_stable = str(stable_value or "")
        instance._cache_dynamic = str(dynamic_value or "")
        instance._context_source_sizes = {
            str(key): max(0, int(value or 0))
            for key, value in (source_sizes or {}).items()
        }
        return instance


def _marked_sections(stable_value="", dynamic_value=""):
    stable = str(stable_value or "").strip()
    dynamic = str(dynamic_value or "").strip()
    if not stable:
        return "", dynamic
    marked_stable = "\n".join((CACHE_STABLE_START_MARKER, stable, CACHE_STABLE_END_MARKER))
    return marked_stable, dynamic


def build_cache_context(
    stable_value="", dynamic_value="", visible_value=None, source_sizes=None
):
    """Build one marked context while preserving the stable prefix exactly.

    The stable part is deliberately emitted before the end marker so compatible
    relays can reuse one exact prefix.  Dynamic material is appended only when
    present; an empty dynamic section never creates a second user turn.
    """
    marked_stable, dynamic = _marked_sections(stable_value, dynamic_value)
    if not marked_stable:
        return str(visible_value if visible_value is not None else dynamic)
    marked_value = marked_stable
    if dynamic:
        marked_value = "\n\n".join((marked_value, CACHE_DYNAMIC_START_MARKER + "\n" + dynamic))
    visible = marked_value if visible_value is None else str(visible_value or "")
    return CacheContext(visible, marked_stable, dynamic, source_sizes=source_sizes)


def split_cache_context(value):
    """Split a marked text envelope without changing either text portion."""
    if isinstance(value, CacheContext):
        stable = value._cache_stable
        dynamic = value._cache_dynamic
        return {
            "marked": bool(stable),
            "stable": stable,
            "dynamic": dynamic,
            "stable_chars": len(stable),
            "dynamic_chars": len(dynamic),
        }
    text = str(value or "")
    marker = CACHE_STABLE_END_MARKER
    if marker not in text:
        return {
            "marked": False,
            "stable": "",
            "dynamic": text,
            "stable_chars": 0,
            "dynamic_chars": len(text),
        }
    stable, dynamic = text.split(marker, 1)
    stable = stable + marker
    dynamic = dynamic.lstrip("\r\n")
    if dynamic.startswith(CACHE_DYNAMIC_START_MARKER):
        dynamic = dynamic[len(CACHE_DYNAMIC_START_MARKER):].lstrip("\r\n")
    return {
        "marked": True,
        "stable": stable,
        "dynamic": dynamic,
        "stable_chars": len(stable),
        "dynamic_chars": len(dynamic),
    }


def append_cache_dynamic(value, extra):
    """Append retry/error material without moving the stable prefix."""
    text = str(value or "")
    addition = str(extra or "").strip()
    if not addition:
        return text
    sections = split_cache_context(value)
    if not sections["marked"]:
        return "\n\n".join(part for part in (text, addition) if part)

    stable = sections["stable"]
    if stable.startswith(CACHE_STABLE_START_MARKER):
        stable = stable[len(CACHE_STABLE_START_MARKER):]
    if CACHE_STABLE_END_MARKER in stable:
        stable = stable.rsplit(CACHE_STABLE_END_MARKER, 1)[0]
    stable = stable.strip()
    dynamic = "\n\n".join(
        part for part in (sections["dynamic"], addition) if part
    )
    visible_value = None
    if isinstance(value, CacheContext) and CACHE_STABLE_START_MARKER not in text:
        visible_value = "\n\n".join(part for part in (text, addition) if part)
    return build_cache_context(stable, dynamic, visible_value=visible_value)


def cache_context_diagnostics(value):
    """Return stable/dynamic sizes and hashes for request diagnostics."""
    sections = split_cache_context(value)
    stable = sections["stable"]
    dynamic = sections["dynamic"]

    def digest(text):
        return hashlib.sha256(str(text or "").encode("utf-8", errors="replace")).hexdigest()

    return {
        "cache_context_schema": CACHE_CONTEXT_SCHEMA_VERSION,
        "cache_context_marked": bool(sections["marked"]),
        "cache_stable_chars": int(sections["stable_chars"]),
        "cache_dynamic_chars": int(sections["dynamic_chars"]),
        "cache_stable_sha256": digest(stable),
        "cache_dynamic_sha256": digest(dynamic),
    }


def _context_heading_sizes(value):
    text = str(value or "")
    matches = list(re.finditer(r"(?m)^【([^】\r\n]+)】[ \t]*(?:\r?\n|$)", text))
    sizes = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        title = match.group(1).strip()
        if title:
            sizes[title] = sizes.get(title, 0) + end - match.end()
    return sizes


class NovelRequestContextLimitError(ValueError):
    """A request exceeded the shared prompt-text ceiling before transport."""

    def __init__(self, diagnostics):
        self.diagnostics = dict(diagnostics or {})
        largest = ", ".join(
            f"{name}={size}"
            for name, size in self.diagnostics.get("largest_context_parts", [])
        ) or "未能按分区识别"

        super().__init__(
            "小说 AI 请求上下文超过统一上限，已在 API 调用前停止；"
            f"system={self.diagnostics.get('system_prompt_chars', 0)}字符，"
            f"user/cache={self.diagnostics.get('user_context_chars', 0)}字符，"
            f"total={self.diagnostics.get('total_context_chars', 0)}字符，"
            f"limit={self.diagnostics.get('context_limit_chars', 0)}字符，"
            f"over={self.diagnostics.get('context_over_limit_chars', 0)}字符；"
            f"最大分区：{largest}。没有执行截断。"
        )


_NON_CONTEXT_ROOT_KEYS = {
    "model", "stream", "temperature", "max_tokens", "reasoning_effort",
    "prompt_cache_key",
}
_NON_CONTEXT_GENERATION_KEYS = {
    "temperature", "maxoutputtokens", "responsemimetype", "reasoning_effort",
}
_NON_CONTEXT_THINKING_KEYS = {
    "thinkingbudget", "thinkinglevel", "type", "enabled",
}
_CACHE_CONTROL_KEYS = {"cache_control", "cachecontrol"}


def _is_provider_metadata_string(path, key, value, parent):
    key_lower = str(key or "").lower()
    normalized_path = tuple(str(item or "").lower() for item in path)
    if not normalized_path and key_lower in _NON_CONTEXT_ROOT_KEYS:
        return True
    if (
        normalized_path
        and normalized_path[-1] == "response_format"
        and key_lower == "type"
    ):
        return True
    if normalized_path == ("output_config",) and key_lower == "effort":
        return True
    if key_lower in _CACHE_CONTROL_KEYS or any(
        item in _CACHE_CONTROL_KEYS for item in normalized_path
    ):
        return True
    if normalized_path and normalized_path[-1] in {
        "generationconfig", "generation_config",
    } and key_lower in _NON_CONTEXT_GENERATION_KEYS:
        return True
    if normalized_path and normalized_path[-1] in {
        "thinkingconfig", "thinking_config", "thinking",
    } and key_lower in _NON_CONTEXT_THINKING_KEYS:
        return True
    if (
        key_lower == "role"
        and len(normalized_path) >= 2
        and normalized_path[-2] in {"messages", "contents"}
        and normalized_path[-1].startswith("[")
    ):
        return True
    if key_lower == "type" and str(value or "").lower() in {
        "text", "image", "tool_use", "tool_result", "thinking",
    } and (
        normalized_path
        and normalized_path[-1].startswith("[")
        and len(normalized_path) >= 2
        and normalized_path[-2] in {"system", "content", "parts"}
        and any(sibling in parent for sibling in ("text", "cache_control", "cacheControl"))
    ):
        return True
    return False


def _iter_provider_payload_text_fields(payload):
    """Yield every context-bearing string in the final provider payload.

    The request builders use different nesting for the same logical prompt:
    OpenAI uses ``messages``, Anthropic uses a top-level ``system`` list and
    Gemini uses ``systemInstruction``/``contents``.  Keeping the traversal in
    one place makes the character limit cover future nested text fields
    without counting transport metadata.
    """
    fields = []

    def walk(value, path=(), section="user", role=""):
        if isinstance(value, dict):
            local_role = str(value.get("role", role) or role).lower()
            for key, child in value.items():
                key_text = str(key)
                key_lower = key_text.lower()
                if key_lower in _CACHE_CONTROL_KEYS:
                    continue
                child_section = section
                if key_lower in {"system", "systeminstruction"}:
                    child_section = "system"
                elif key_lower in {"messages", "contents"}:
                    child_section = "user"
                elif local_role == "system" and key_lower in {"content", "text", "parts"}:
                    child_section = "system"
                if isinstance(child, str):
                    if _is_provider_metadata_string(path, key_text, child, value):
                        continue
                    bucket = child_section
                    if key_lower in {"system", "systeminstruction"}:
                        bucket = "system"
                    elif local_role == "system" and key_lower in {"content", "text"}:
                        bucket = "system"
                    part_name = ".".join((*path, key_text)) or key_text
                    fields.append((bucket, part_name, child))
                else:
                    walk(child, (*path, key_text), child_section, local_role)
        elif isinstance(value, (list, tuple)):
            for index, child in enumerate(value):
                walk(child, (*path, f"[{index}]"), section, role)
        elif isinstance(value, str):
            part_name = ".".join(path) or "request_text"
            fields.append((section, part_name, value))

    walk(payload)
    return fields


def _request_payload_text_diagnostics(payload):
    sizes = {"system": 0, "user": 0}
    parts = {}
    for section, part_name, text in _iter_provider_payload_text_fields(payload):
        sizes[section] += len(text)
        parts[part_name] = parts.get(part_name, 0) + len(text)
    largest_parts = sorted(parts.items(), key=lambda item: (-item[1], item[0]))[:12]
    return sizes, largest_parts


def novel_request_context_diagnostics(system_prompt, user_text, limit):
    """Measure the logical system and user context in characters."""
    system = str(system_prompt or "")
    user = str(user_text or "")
    sections = split_cache_context(user_text)
    user_chars = (
        int(sections["stable_chars"]) + int(sections["dynamic_chars"])
        if sections["marked"] else len(user)
    )
    total = len(system) + user_chars

    result = {
        "context_limit": max(0, int(limit or 0)),
        "context_limit_chars": max(0, int(limit or 0)),
        "context_unit": "chars",
        "system_prompt_chars": len(system),
        "user_context_chars": user_chars,
        "total_context_chars": total,
        "context_remaining_chars": int(limit or 0) - total,
        "context_over_limit_chars": max(0, total - max(0, int(limit or 0))),
        "cache_context_marked": bool(sections["marked"]),
        "cache_stable_chars": int(sections["stable_chars"]),
        "cache_dynamic_chars": int(sections["dynamic_chars"]),
        "context_truncated": False,
    }

    # Add partition sizes
    parts = {
        f"user.{key}": int(value)
        for key, value in getattr(user_text, "_context_source_sizes", {}).items()
        if str(key).strip()
    } if isinstance(getattr(user_text, "_context_source_sizes", {}), dict) else {}

    if not parts:
        for key, value in _context_heading_sizes(user).items():
            parts[f"user.{key}"] = value
    for key, value in _context_heading_sizes(system).items():
        parts[f"system.{key}"] = value

    result["largest_context_parts"] = sorted(parts.items(), key=lambda item: (-item[1], item[0]))[:12]

    return result


def enforce_novel_request_context_limit(system_prompt, user_text, limit):
    diagnostics = novel_request_context_diagnostics(system_prompt, user_text, limit)
    if diagnostics["total_context_chars"] > diagnostics["context_limit_chars"]:
        raise NovelRequestContextLimitError(diagnostics)
    return diagnostics


def enforce_novel_request_payload_context_limit(payload, user_text, limit):
    """Check all text in the final provider body, including future text fields."""
    sizes, largest_parts = _request_payload_text_diagnostics(payload)
    cache = split_cache_context(user_text)
    system_chars = sizes["system"]
    user_chars = sizes["user"]
    total = system_chars + user_chars
    diagnostics = {
        "context_limit": max(0, int(limit or 0)),
        "context_limit_chars": max(0, int(limit or 0)),
        "context_unit": "chars",
        "system_prompt_chars": system_chars,
        "user_context_chars": user_chars,
        "total_context_chars": total,
        "context_remaining_chars": int(limit or 0) - total,
        "context_over_limit_chars": max(0, total - max(0, int(limit or 0))),
        "cache_context_marked": bool(cache["marked"]),
        "cache_stable_chars": int(cache["stable_chars"]),
        "cache_dynamic_chars": int(cache["dynamic_chars"]),
        "largest_context_parts": largest_parts,
        "context_truncated": False,
    }
    if total > diagnostics["context_limit_chars"]:
        raise NovelRequestContextLimitError(diagnostics)
    return diagnostics


def anthropic_user_content(value):
    """Serialize stable and dynamic text as Claude content blocks."""
    sections = split_cache_context(value)
    if not sections["marked"]:
        return str(value or "")
    blocks = [
        {
            "type": "text",
            "text": sections["stable"],
            "cache_control": {"type": "ephemeral"},
        }
    ]
    if sections["dynamic"]:
        blocks.append({"type": "text", "text": sections["dynamic"]})
    return blocks


def openai_user_messages(value):
    """Serialize the stable prefix and dynamic tail as separate user turns."""
    sections = split_cache_context(value)
    if not sections["marked"]:
        return [{"role": "user", "content": str(value or "")}]
    messages = [{"role": "user", "content": sections["stable"]}]
    if sections["dynamic"]:
        messages.append({"role": "user", "content": sections["dynamic"]})
    return messages


def gemini_user_parts(value):
    """Serialize the boundary as same-turn Gemini text parts.

    Consecutive user contents are not used here because some native Gemini
    gateways require alternating roles.  Same-turn parts preserve the exact
    visible text while keeping the stable prefix at the front of the request.
    """
    sections = split_cache_context(value)
    if not sections["marked"]:
        return [{"text": str(value or "")}]
    parts = [{"text": sections["stable"]}]
    if sections["dynamic"]:
        parts.append({"text": sections["dynamic"]})
    return parts

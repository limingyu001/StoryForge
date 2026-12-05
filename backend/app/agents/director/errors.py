"""Error codes and structured validation issues (docs section 5 / 6).

``E010``-``E023`` are internal validation codes; they never reach the API
response directly and are always surfaced as ``E301`` when a plan degrades.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Job-level errors: code -> (retryable, user-facing Chinese message)
JOB_ERRORS: dict[str, tuple[bool, str]] = {
    "E101": (False, "素材分析结果不可用，请重新分析"),
    "E102": (False, "素材时长不够，无法生成 10 分钟成片"),
    "E201": (True, "规划失败，请重试"),
    "E202": (True, "分镜生成失败，请重试"),
    "E301": (False, "方案已按规则兜底，建议人工检查"),
    "E401": (False, "本次生成超出成本上限"),
    "E501": (False, "方案多次未通过，请补充更明确的需求"),
    "E601": (True, "生成超时，请重试"),
    # Conversation revisions (not part of the one-shot job state machine).
    "E701": (False, "没有找到你要修改的镜头或片段，请选得更具体一些"),
    "E702": (False, "剪辑 Agent 暂时不支持这类修改"),
    "E703": (False, "这次修改需要改变镜头列表，请确认是否升级为框架级修改"),
    "E704": (False, "方案或时间线已经变化，请刷新后重试"),
    "E705": (False, "导演会话状态异常，请重新打开会话"),
    "E706": (False, "剪辑 Agent 还没有接入，暂时只能预览修改"),
}

# Validation error codes emitted by R01-R14.
VALIDATION_CODES: dict[str, str] = {
    "E010": "JSON 可解析，无多余顶层字段，必填齐全",
    "E011": "in_ms < out_ms 且在素材时长范围内",
    "E012": "单镜头时长落在 [min_shot_ms, max_shot_ms]",
    "E013": "shot_id 连续、act_id 存在且幕 media_ids 匹配",
    "E014": "evidence_refs 非空且 ID 在 index 中存在",
    "E015": "镜头按时间轴顺序排列（非线性需 montage）",
    "E016": "总时长在目标 ±5% 内",
    "E017": "字幕区间落在所属 shot 内且字数达标",
    "E018": "music_cue_id 已定义；native_only 时 cues 为空",
    "E019": "speed / transition_ms 与开关一致",
    "E020": "镜头数 / 单幕镜头数 / 幕数达标",
    "E021": "同一素材区间被两个 shot 重叠使用",
    "E022": "evidence_refs 归属素材与 source.media_id 一致",
    "E023": "music_cues 不越界且相邻 cue 有 fade 交叠",
}

# R12 and R14 are warnings, not errors.
WARNING_CODES = frozenset({"E021", "E023"})


class ValidationIssue(BaseModel):
    """One deterministic finding. ``rule`` is the R-number, ``code`` the E-number."""

    model_config = ConfigDict(extra="forbid")

    rule: str
    code: str
    message: str
    severity: Literal["error", "warning"] = "error"
    shot_id: str | None = None
    act_id: str | None = None


class ValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [item for item in self.issues if item.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [item for item in self.issues if item.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(
        self,
        rule: str,
        code: str,
        message: str,
        *,
        shot_id: str | None = None,
        act_id: str | None = None,
        severity: Literal["error", "warning"] | None = None,
    ) -> None:
        self.issues.append(
            ValidationIssue(
                rule=rule,
                code=code,
                message=message,
                severity=severity
                or ("warning" if code in WARNING_CODES else "error"),
                shot_id=shot_id,
                act_id=act_id,
            )
        )

    def error_codes(self) -> list[str]:
        return [item.code for item in self.errors]

    def acts_with_errors(self) -> set[str]:
        """Used by repairing: only re-run the acts that actually failed."""

        result: set[str] = set()
        for issue in self.errors:
            if issue.act_id:
                result.add(issue.act_id)
        return result


class DirectorJobError(Exception):
    """Raised when a job reaches ``failed``."""

    def __init__(self, code: str, detail: str = "") -> None:
        retryable, message = JOB_ERRORS.get(code, (False, "导演方案生成失败"))
        super().__init__(f"{code}: {message}" + (f" ({detail})" if detail else ""))
        self.code = code
        self.message = message
        self.retryable = retryable
        self.detail = detail

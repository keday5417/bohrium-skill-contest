"""Use the audience and time window to select claims, schedule pages and prepare answers."""

from __future__ import annotations

import math
import re

from inputs import ROLES, STRENGTHS, TOPICS, configured, issue, normalize, numbers


GOALS = {
    "group_progress": r"组会|进度汇报|lab meeting|group meeting|progress",
    "thesis_defense": r"开题|中期|答辩|thesis|defen[cs]e|milestone review",
    "funding_review": r"基金|项目评审|经费|funding|grant|proposal panel|project review",
    "conference_oral": r"顶会|口头报告|会议报告|conference|oral (?:talk|presentation)",
}
AUDIENCES = {
    "cross_disciplinary": r"跨领域|跨学科|非本领域|cross[- ](?:disciplin|field)|mixed field|non[- ]specialist|funding panel|generalist",
    "specialists": r"同行|领域专家|专业听众|specialist|domain expert|academic peers|expert audience",
    "advisor_group": r"导师|组会|课题组|advisor|supervisor|lab group|lab meeting",
}
PROFILE = {
    "cross_disciplinary": (0.36, 0.14, "plain", "conceptual", "primary_comparison",
                            ("有限证据能支持哪项决策？", "Who benefits within the tested scope?"),
                            ("是否外推过度、对照是否公平", "extrapolation and comparator fairness")),
    "specialists": (0.17, 0.29, "selective", "technical", "method_and_controls",
                    ("技术增量和稳健性在哪里？", "Where are the technical advance and robustness checks?"),
                    ("机制假设、统计口径与边界", "mechanism assumptions, statistical comparisons and scope")),
    "advisor_group": (0.20, 0.26, "selective", "technical", "method_and_controls",
                      ("进度风险在哪里，下一步验证什么？", "Which risks or unresolved tests should be addressed next?"),
                      ("数据完整性、资源与已完成范围", "data completeness, resources and completed scope")),
}
FOCUS = {
    "group_progress": ("进度与下一步验证", "progress and the next test"),
    "thesis_defense": ("创新点、证据与适用边界", "novelty, evidence and scope"),
    "funding_review": ("应用收益与证据风险", "application value and evidence risk"),
    "conference_oral": ("新颖性与关键结果的统计稳健性", "novelty and statistical robustness of the primary result"),
}
ROLE_NAMES = {
    "problem": ("研究问题", "Research question"),
    "insight": ("关键洞察", "Key insight"),
    "method": ("核心方法", "Core approach"),
    "evidence": ("关键证据", "Key evidence"),
    "limitations": ("适用边界", "Scope and limitations"),
    "conclusion": ("结论", "Takeaway"),
}
QUESTIONS = {
    "assumptions": ("方法成立需要哪些假设？哪些假设仍待验证？", "Which assumptions does the method require, and which remain untested?"),
    "mechanism": ("结论由哪个机制支撑？有独立机制验证吗？", "What mechanism supports the finding, and was it independently tested?"),
    "baselines": ("基线与新方法是否在等价条件下比较？", "Were the baselines compared under equivalent conditions?"),
    "data": ("数据范围、指标、分母与统计口径是什么？", "What are the data scope, metric, denominator and comparison protocol?"),
    "limitations": ("哪些结论超出当前材料的验证范围？", "Which conclusions are outside the verified scope?"),
}
UNIVERSAL = re.compile(
    r"(?:全面|全方位)(?:优于|优越|领先|胜出)|绝对(?:优于|优越|领先|正确|可靠|有效|成立)|在所有(?:场景|条件|数据集)|无论何种(?:场景|条件)|完全(?:解决|消除|证实|证明)|无可争议|毫无疑问|业界最佳"
    r"|\buniversal(?:ly)?\b|\bguarantee[sd]?\b|\bconclusive(?:ly)?\b|\bwithout exception\b"
    r"|\b(?:always|everywhere) outperforms?\b|\bacross all (?:settings|conditions|domains|datasets)\b|\bbest[- ]in[- ]class\b", re.I)
STRONG = re.compile(
    r"证明|证实|显著(?:提升|改善|优于|降低|减少|增加)|决定性|确定(?:导致|优于)|因果关系"
    r"|\bprov(?:es?|ed|ing)\b|\bconclusively\b|\bstatistically significant(?:ly)?\b"
    r"|\bcaus(?:es?|ed|al effect)\b|\b(?:always|definitively)\b", re.I)
ASSERTION = re.compile(
    r"优于|领先|提升|降低|改善|证据表明|结果显示|\boutperform\w*\b|\bimprov\w*\b"
    r"|\b(?:increase|decrease|reduce|demonstrat|establish)\w*\b", re.I)
HEDGE = re.compile(r"未(?:获|验|报告|知|核|有|证|能|提供|测)|待(?:核查|验证|确认)|尚(?:未|无)|缺(?:少|失)|不可|无法"
                   r"|\b(?:unverified|unclear|unconfirmed|not (?:provided|reported|verified|established)|unavailable|missing|unknown|unresolved|insufficient)\b", re.I)


def localized(language, pair):
    return pair[0] if language == "zh-CN" else pair[1]


def language_of(context):
    value = configured(context["case"], "language", "locale", "output_language", "presentation_language")
    if value:
        return "zh-CN" if re.search(r"^zh|Chinese|中文|汉语", str(value), re.I) else "en-US"
    sample = " ".join((context["title"], context["task"][:300], str(context["case"].get("target", ""))))
    return "zh-CN" if re.search(r"[\u4e00-\u9fff]", sample) else "en-US"


def _task_value(task, labels):
    match = re.search(rf"^\s*(?:[-*]\s*)?(?:\*\*)?(?:{labels})(?:\*\*)?\s*[:：]\s*(.+)$", task, re.I | re.M)
    return match.group(1).strip().strip("*") if match else ""


def _label(value):
    if isinstance(value, dict):
        return str(value.get("label") or value.get("type") or value.get("name") or value.get("description") or "")
    if isinstance(value, list):
        return " / ".join(_label(item) for item in value)
    return str(value or "")


def _integer(value, name, *, zero=False):
    if type(value) is int and value >= int(not zero):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
        return _integer(int(value), name, zero=zero)
    raise ValueError(f"{name} must be an integer {'≥ 0' if zero else '≥ 1'}")


def _duration_seconds(value, minutes=False):
    if isinstance(value, bool):
        raise ValueError("Duration must be numeric, with minutes or seconds")
    if type(value) in (int, float):
        total = value * (60 if minutes else 1)
    elif isinstance(value, str):
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(s|secs?|秒|seconds?|m|mins?|分钟|minutes?)?\s*", value, re.I)
        if not match:
            raise ValueError(f"Unrecognized duration: {value}")
        suffix = (match.group(2) or "").lower()
        minute_unit = suffix.startswith("m") or suffix == "分钟"
        total = float(match.group(1)) * (60 if minute_unit or (minutes and not suffix) else 1)
    else:
        raise ValueError("Duration must be numeric, with minutes or seconds")
    if not math.isfinite(total) or total < 1 or int(total) != total:
        raise ValueError("Duration must resolve to a positive whole second")
    return int(total)


def make_profile(context):
    case, task = context["case"], context["task"]
    language = language_of(context)
    warnings = []
    goal_input = _label(configured(case, "goal", "presentation_goal", "talk_goal", "presentation_type", "scenario",
                                   "report_type", "objective")) or _task_value(task, "汇报目标|汇报类型|报告目标|goal|objective|presentation type")
    audience_raw = configured(case, "audience", "audience_profile", "target_audience", "listeners")
    audience_input = _label(audience_raw) or _task_value(task, "目标听众|听众画像|听众|受众|audience")
    goal = next((key for key, pattern in GOALS.items() if re.search(pattern, goal_input, re.I) or goal_input == key), "")
    if not goal and not goal_input:
        goal = next((key for key, pattern in GOALS.items() if re.search(pattern, task, re.I)), "")
    if not goal:
        goal = "conference_oral"
        warnings.append(issue("goal_inferred", "No recognized report goal was supplied; the profile uses a research oral format."))
    audience_type = next((key for key, pattern in AUDIENCES.items()
                          if re.search(pattern, audience_input, re.I) or audience_input == key), "")
    if not audience_type and not audience_input:
        audience_type = next((key for key, pattern in AUDIENCES.items() if re.search(pattern, task, re.I)), "")
    if not audience_type:
        audience_type = {"funding_review": "cross_disciplinary", "group_progress": "advisor_group"}.get(goal, "specialists")
        if not audience_input or audience_input.lower() not in {"experts", "researchers", "同行专家"}:
            warnings.append(issue("audience_inferred", "Audience composition was inferred from the report goal."))
    secondary = [key for key, pattern in AUDIENCES.items()
                 if key != audience_type and re.search(pattern, audience_input, re.I)]
    background, methods, terms, formulas, visuals, concern, challenge = PROFILE[audience_type]
    raw_prior = (audience_raw.get("prior_knowledge", audience_raw.get("knowledge_level", ""))
                 if isinstance(audience_raw, dict) else configured(case, "prior_knowledge", "knowledge_level"))
    raw_concerns = (audience_raw.get("concerns", audience_raw.get("priorities"))
                    if isinstance(audience_raw, dict) else configured(case, "audience_concerns"))
    raw_challenges = (audience_raw.get("likely_challenges", audience_raw.get("objections"))
                      if isinstance(audience_raw, dict) else configured(case, "likely_challenges"))
    prior = _label(raw_prior)
    if re.search(r"入门|非本领域|缺少.{0,10}背景|novice|introductory|limited background|no prior", prior, re.I):
        background, methods = min(0.43, background + 0.06), max(0.12, methods - 0.03)
        terms, formulas, visuals = "plain", "conceptual", "primary_comparison"
    elif re.search(r"熟悉本领域|资深领域|domain[_ -](?:familiar|expert)|advanced field|expert knowledge", prior, re.I):
        background, methods = max(0.13, background - 0.04), min(0.34, methods + 0.04)
        terms, formulas, visuals = "selective", "technical", "method_and_controls"

    seconds = configured(case, "duration_seconds", "total_seconds", "total_duration_seconds", "talk_seconds",
                         "time_limit_seconds", "time_budget_seconds", "duration_s", "total_talk_time_sec")
    minutes = configured(case, "duration_minutes", "talk_minutes", "time_minutes", "time_limit_min",
                         "time_limit_minutes", "duration_min")
    generic = configured(case, "duration", "time_budget", "speaking_time", "total_duration", "talk_length")
    if isinstance(generic, dict):
        seconds = seconds if seconds is not None else generic.get("seconds")
        minutes = minutes if minutes is not None else generic.get("minutes")
        generic = None
    if seconds is not None:
        seconds = _duration_seconds(seconds)
    elif minutes is not None:
        seconds = _duration_seconds(minutes, minutes=True)
    elif generic is not None:
        duration_unit = str(configured(case, "duration_unit", "time_unit") or "").lower()
        seconds = _duration_seconds(generic, minutes=duration_unit in {"m", "min", "minutes", "minute", "分钟"})
    else:
        match = re.search(r"(\d+(?:\.\d+)?)\s*(分钟|minutes?|mins?\b|秒|seconds?|secs?\b)", task, re.I)
        if match:
            seconds = _duration_seconds(match.group())
        else:
            seconds = 600
            warnings.append(issue("duration_defaulted", "No duration was found; provisional timing uses 600 seconds."))
    cap = configured(case, "max_slides", "max_pages", "page_limit", "slide_limit", "slide_budget",
                     "slide_count", "max_slide_count", "slide_count_limit", "maximum_slides", "exact_slide_count", "required_slide_count")
    if isinstance(cap, dict):
        cap = next((cap[key] for key in ("max", "maximum", "total", "count") if key in cap), None)
    if isinstance(cap, str) and not cap.isdecimal():
        match = re.search(r"(?:[-–—至]\s*)?(\d+)\s*(?:页|张|slides?|pages?)", cap, re.I)
        cap = match.group(1) if match else cap
    if cap is None:
        match = re.search(r"(?:[限≤至]|up to\s+|max(?:imum)?\s+|at most\s+|no more than\s+)?(\d+)\s*(?:页|张|slides?\b)", task, re.I)
        if match:
            cap = match.group(1)
        else:
            cap = 8
            warnings.append(issue("page_cap_defaulted", "No page cap was found; the provisional cap is 8 slides."))
    cap = _integer(cap, "max_slides")
    minimum = configured(case, "min_slide_seconds", "min_seconds_per_slide", "min_page_seconds")
    maximum = configured(case, "max_slide_seconds", "max_seconds_per_slide", "max_page_seconds")
    minimum = _integer(minimum if minimum is not None else min(25, seconds), "min_slide_seconds")
    maximum = _integer(maximum if maximum is not None else 150, "max_slide_seconds")
    if maximum < minimum:
        raise ValueError("Slide timing bounds are reversed")
    backups = configured(case, "backup_slides", "qa_backup_slides", "max_backup_slides")
    requested_backups = _integer(backups, "backup_slides", zero=True) if backups is not None else None
    exact = configured(case, "exact_slide_count", "required_slide_count")
    exact = _integer(exact, "exact_slide_count") if exact is not None else None
    if exact is not None and exact > cap:
        raise ValueError("Required slide count exceeds the total slide cap")
    preferred = configured(case, "preferred_layouts", "layout_map", "slide_layouts")
    return {
        "goal": goal, "stated_goal": goal_input, "audience_type": audience_type, "stated_audience": audience_input,
        "secondary_audience_types": secondary,
        "prior_knowledge": raw_prior or ("mixed" if audience_type == "cross_disciplinary" else "domain_familiar"),
        "top_concerns": raw_concerns or [localized(language, concern)],
        "likely_challenges": raw_challenges or [localized(language, challenge)],
        "content_policy": {"target_background_share": background, "target_method_share": methods,
                           "term_density": terms, "formula_depth": formulas, "visual_depth": visuals,
                           "conclusion_focus": localized(language, FOCUS[goal])},
        "budget": {"duration_seconds": seconds, "max_slides": cap, "min_slide_seconds": minimum,
                   "max_slide_seconds": maximum, "requested_backup_slides": requested_backups,
                   "exact_slide_count": exact, "backup_seconds": 0},
        "preferred_layouts": preferred if isinstance(preferred, dict) else {},
        "language": language, "uncertainty": warnings,
    }


def claim_errors(text, strength):
    if UNIVERSAL.search(text):
        return ["unbounded or universal wording"]
    if strength != "direct_experiment" and STRONG.search(text):
        return ["strong inference wording exceeds evidence strength"]
    if strength == "unverified_or_missing" and not HEDGE.search(text):
        return ["unverified evidence requires explicit uncertainty"]
    if strength == "unverified_or_missing" and ASSERTION.search(text):
        return ["positive outcome wording on unverified evidence"]
    if strength == "bounded_inference" and ASSERTION.search(text):
        tentative = r"可能|提示|在.{1,18}(?:范围|条件|样本)|\b(?:could|may|might|suggest\w*|within|in the tested)\b"
        if not re.search(tentative, text, re.I):
            return ["inference is missing a scope or uncertainty qualifier"]
    return []


def missing_text(role, language):
    topic = localized(language, ROLE_NAMES.get(role, ROLE_NAMES["evidence"]))
    return (f"{topic}仍有材料待核查" if language == "zh-CN" else f"{topic} remains unverified in the supplied material")


def calibrated(text, strength, role, language):
    if not text or strength == "unverified_or_missing":
        return missing_text(role, language)
    if strength == "bounded_inference" and ASSERTION.search(text) and not UNIVERSAL.search(text) and not STRONG.search(text):
        text = ("现有材料提示，" if language == "zh-CN" else "Within the reported setting, the material suggests that ") + text
    return text if not claim_errors(text, strength) else missing_text(role, language)


def _ranking(item, profile):
    role = item["role"]
    strength = STRENGTHS.index(item["strength"])
    technical = profile["content_policy"]["term_density"] != "plain"
    detail = int(bool(item["detail"])) if technical else 0
    plain = 2 * int(bool(item["plain_claim"])) if not technical else 0
    detail += int(bool(item["visuals"])) if role in {"method", "evidence"} else 0
    return (-strength, -item["priority"], -(plain + detail), item["evidence_id"])


def _budget(profile, items):
    budget = profile["budget"]
    total, cap = budget["duration_seconds"], budget["max_slides"]
    low, high = budget["min_slide_seconds"], budget["max_slide_seconds"]
    requested = budget["requested_backup_slides"]
    warns = []
    if requested is None:
        backups = 2 if total >= 720 and cap >= 10 else int(total >= 420 and cap >= 7)
    else:
        backups = requested
    minimum_count = max(1, math.ceil(total / high))
    reserve_bound = max(0, cap - min(cap, max(minimum_count, min(cap, 4))))
    backups = min(backups, reserve_bound, len(items), 5)
    if requested is not None and requested != backups:
        warns.append(issue("backup_budget", "Backup allocation was reduced by the cap or available evidence.",
                           requested=requested, allocated=backups))
    exact = budget["exact_slide_count"]
    if exact is not None:
        backups = min(backups, max(0, exact - min(exact, max(1, min(minimum_count, exact)))))
    preferred_count = 6 if total <= 360 else 7 if total <= 690 else 8 if total <= 960 else 10
    if profile["goal"] == "group_progress" and total >= 720:
        preferred_count += 1
    available = (exact or cap) - backups
    max_by_time = total // low
    main = max(1, min(available, max_by_time, max(preferred_count, minimum_count)))
    if exact is not None:
        main = available
    planned = min(total, main * high)
    if planned < main * low:
        raise ValueError("Required main slides cannot satisfy the minimum duration inside the given total")
    if planned != total:
        warns.append(issue("timing_infeasible", "The requested time exceeds the total allowed by the page cap and per-slide bounds.",
                           requested_seconds=total, planned_seconds=planned, gap_seconds=total - planned))
    return main, backups, planned, warns


def _timeline(slides, planned_seconds, low, high, profile):
    background = profile["content_policy"]["target_background_share"]
    method = profile["content_policy"]["target_method_share"]
    role_weights = dict(zip(ROLES, [background * 0.58, background * 0.42, method,
                                  (1 - background - method) * 0.59,
                                  (1 - background - method) * 0.24, (1 - background - method) * 0.17]))
    occurrences = {role: sum(role in slide["arc_roles"] for slide in slides) for role in ROLES}
    weights = [sum(role_weights[role] / occurrences[role] for role in slide["arc_roles"]) for slide in slides]
    total_weight = sum(weights)
    nominal = [planned_seconds * weight / total_weight for weight in weights]
    allocation = [low] * len(slides)
    for _ in range(planned_seconds - low * len(slides)):
        index = max((candidate for candidate in range(len(slides)) if allocation[candidate] < high),
                    key=lambda candidate: (nominal[candidate] - allocation[candidate], weights[candidate], -candidate))
        allocation[index] += 1
    offset = 0
    for slide, seconds in zip(slides, allocation):
        slide.update(seconds=seconds, starts_at_seconds=offset, ends_at_seconds=offset + seconds)
        offset += seconds


def _groups(main, sorted_items, profile, time):
    if main <= 5:
        return {
            1: [("evidence", list(ROLES))],
            2: [("problem", ["problem", "insight", "method"]), ("evidence", ["evidence", "limitations", "conclusion"])],
            3: [("problem", ["problem", "insight"]), ("evidence", ["method", "evidence"]), ("conclusion", ["limitations", "conclusion"])],
            4: [("problem", ["problem", "insight"]), ("method", ["method"]), ("evidence", ["evidence"]), ("conclusion", ["limitations", "conclusion"])],
            5: [("problem", ["problem", "insight"]), ("method", ["method"]), ("evidence", ["evidence"]), ("limitations", ["limitations"]), ("conclusion", ["conclusion"])],
        }[main]
    counts = dict.fromkeys(ROLES, 1)
    if profile["goal"] == "group_progress":
        priority = ("method", "limitations", "evidence", "insight", "problem", "conclusion")
    elif profile["audience_type"] == "cross_disciplinary":
        priority = ("evidence", "problem", "limitations", "insight", "method", "conclusion")
    else:
        priority = ("evidence", "method", "limitations", "insight", "problem", "conclusion")
    for _ in range(main - len(ROLES)):
        eligible = [role for role in priority if len(sorted_items[role]) > counts[role]]
        if not eligible:
            break
        selected = max(eligible, key=lambda role: (-counts[role], -priority.index(role)))
        counts[selected] += 1
    return [(role, [role]) for role in ROLES for _ in range(counts[role])]


def _short(text, ceiling=140):
    if len(text) <= ceiling:
        return text
    # Keep source sentences intact when editorial compression cannot safely preserve their scope.
    return ""


def _display(item, profile):
    expected = evaluate_claim(item, profile)
    return expected[0]


def evaluate_claim(item, profile):
    language = profile["language"]
    language_plain = profile["content_policy"]["term_density"] == "plain"
    preferred = item.get("plain_claim") if language_plain else None
    value = _short(preferred or item["claim"])
    strength = item["strength"]
    display = calibrated(value, strength, item["role"], language)
    if display == missing_text(item["role"], language):
        strength = "unverified_or_missing"
    return display, strength


def _locator(item):
    observed = item.get("anchor") or {}
    anchor = ""
    if observed:
        first, last = observed["line_start"], observed["line_end"]
        anchor = f"L{first}" + (f"–{last}" if last != first else "")
        if observed.get("page"):
            anchor = f"p.{observed['page']} {anchor}"
    return {"evidence_id": item["evidence_id"], "source_id": item["source_id"],
            "locator": item["locator"], "observed_anchor": anchor, "strength": item["strength"]}


def _formatted_locator(item):
    locator = _locator(item)
    location = item["locator"] or locator["observed_anchor"]
    return f"{item['source_id']} · {location}" if item["source_id"] and location else ""


def _question(topic, slides, all_items, profile, index):
    language = profile["language"]
    primaries = {slide["evidence_ids"][0]: slide for slide in slides if slide["evidence_ids"]}
    preferred_roles = {"assumptions": ("insight", "method"), "mechanism": ("method", "insight"),
                       "baselines": ("evidence",), "data": ("evidence", "method"), "limitations": ("limitations", "conclusion")}
    relevant = [item for item in all_items if topic in item["qa_topics"]]
    if topic in {"limitations", "assumptions"}:
        relevant.sort(key=lambda item: (not bool(item["missing_reason"]), item["role"] not in preferred_roles[topic],
                                        _ranking(item, profile)))
    else:
        relevant.sort(key=lambda item: (item["role"] not in preferred_roles[topic], _ranking(item, profile)))
    if not relevant:
        relevant = [item for role in preferred_roles[topic] for item in sorted(all_items, key=lambda i: _ranking(i,profile))
                    if item["role"] == role]
    verified = [item for item in relevant if _display(item, profile) != missing_text(item["role"], language)]
    missing = next((item for item in relevant if item["strength"] == "unverified_or_missing"), None)
    answer_items = verified[:1]
    if missing:
        answer_items.append(missing)
    main = [primaries[item["evidence_id"]]["slide_id"] for item in answer_items if item["evidence_id"] in primaries]
    if not main:
        main = [slide["slide_id"] for slide in slides if set(slide["arc_roles"]).intersection(preferred_roles[topic])][:1]
    if not main:
        main = [slides[-1]["slide_id"]]
    answer = []
    for item in answer_items:
        _value, strength = evaluate_claim(item, profile)
        # Use the same words and metrics as the visible claim when it is the primary source.
        point = primaries[item["evidence_id"]]["single_claim"] if item["evidence_id"] in primaries else _value
        answer.append({"text": point, "evidence_ids": [item["evidence_id"]], "evidence_strength": strength})
    boundaries = {
        "assumptions": ("答复时说明假设和验证范围，未记录的检验标为待核查。", "State the assumptions and tested scope. Mark undocumented checks as unverified."),
        "mechanism": ("区分方法描述与独立机制验证。", "Distinguish a method description from an independent mechanism test."),
        "baselines": ("只在列出的对照、数据和预算范围内解读比较。", "Interpret the comparison within the documented evaluators, data and budget."),
        "data": ("先对齐样本、统计单位与指标口径，再讨论差异。", "Align the sample, statistic and measurement unit before interpreting differences."),
        "limitations": ("把适用范围、未报告的测试与后续验证分别说明。", "State the scope, unreported checks and what further validation would address."),
    }
    if not answer:
        answer.append({"text": localized(language, ("现有材料中相应细节未核实。", "The requested detail remains unverified in the supplied material.")),
                       "evidence_ids": [], "evidence_strength": "unverified_or_missing"})
    return {"qa_id": f"qa-{index:02}", "topic": topic, "question": localized(language, QUESTIONS[topic]),
            "answer_points": answer, "defense_boundary": localized(language, boundaries[topic]),
            "evidence_ids": [item["evidence_id"] for item in answer_items], "sources": [_locator(item) for item in answer_items],
            "main_slide_ids": list(dict.fromkeys(main)), "backup_slide_ids": []}


def _talk_text(slide, next_slide, profile):
    language = profile["language"]
    role = slide["role"]
    focus = profile["content_policy"]["conclusion_focus"]
    opening = {
        "problem": ("先请听众对齐判断标准，再交代问题会影响哪项决策。", "Start with the decision criterion. Explain why the problem matters for this audience."),
        "insight": ("先用一句过渡指出切入点，再说明它回应了上页的哪项约束。", "Name the change in perspective and relate it to the previous constraint."),
        "method": ("沿输入、处理与输出来讲。把影响判断的假设放在前面。", "Walk from input to intervention to output. Surface the assumption that drives the interpretation."),
        "evidence": ("先指明比较对象和指标，再解读差异。把范围限定在实际记录的条件中。", "Orient listeners to the comparator and metric before interpreting the difference within the reported conditions."),
        "limitations": ("给听众留读数时间，再交代哪项检验需要补做。", "Leave a beat to read the evidence, then name the remaining check."),
        "conclusion": (f"收束到{focus}，再邀请针对证据范围的追问。", f"Return to {focus} and invite a question about the evidence boundary."),
    }
    if role == "backup":
        notes = [localized(language, ("主讲 0 秒。答问时先复述问题，再以引用中的口径回答。",
                                      "Scheduled talk time 0 s. Restate the question and answer under the cited protocol."))]
    else:
        time = (f"讲时 {slide['seconds']} 秒（{slide['starts_at_seconds']}–{slide['ends_at_seconds']} 秒）。"
                if language == "zh-CN" else f"Speak for {slide['seconds']} s ({slide['starts_at_seconds']}–{slide['ends_at_seconds']} s).")
        notes = [time, localized(language, opening[role])]
        if slide["visuals"]:
            notes.append(localized(language, ("指向图表的量纲与比较组，再提示听众看关键差异。",
                                               "Point to the units and comparison groups before interpreting the difference.")))
        if next_slide:
            name = localized(language, ROLE_NAMES[next_slide["role"]])
            notes.append(f"过渡：接着看{name}。" if language == "zh-CN" else f"Transition: move to {name.lower()}.")
    if slide["qa_ids"]:
        notes.append(("答问索引 " if language == "zh-CN" else "Question index ") + ", ".join(slide["qa_ids"]) + ".")
    return notes


def make_plan(context, profile):
    language, budget = profile["language"], profile["budget"]
    items = context["items"]
    index = {item["evidence_id"]: item for item in items}
    by_role = {role: sorted((item for item in items if item["role"] == role),
                           key=lambda item: _ranking(item, profile)) for role in ROLES}
    main_count, backup_count, planned_seconds, warnings = _budget(profile, items)
    warnings.extend(profile["uncertainty"])
    groups = _groups(main_count, by_role, profile, planned_seconds)
    main_count = len(groups)
    if planned_seconds > main_count * budget["max_slide_seconds"]:
        # Add role-specific pages for honest open questions if evidence is too sparse to fill the time.
        # Each additional page keeps its position within the narrative role.
        while len(groups) < math.ceil(planned_seconds / budget["max_slide_seconds"]):
            location = max(index for index, group in enumerate(groups) if group[0] == "evidence")
            groups.insert(location + 1, ("evidence", ["evidence"]))
        main_count = len(groups)
    if budget["exact_slide_count"] is not None:
        while len(groups) + backup_count < budget["exact_slide_count"]:
            location = max(index for index, group in enumerate(groups) if group[0] == "evidence")
            groups.insert(location + 1, ("evidence", ["evidence"]))
        main_count = len(groups)
    main, backup, used, definitions = [], [], set(), set()
    selected_terms = 0
    visual_ids = set()
    for role, arc in groups:
        primary = next((item for item in by_role[role] if item["evidence_id"] not in used), None)
        claim = missing_text(role, language)
        strength = "unverified_or_missing"
        body, identifiers, visuals = [], [], []
        if primary:
            identifiers.append(primary["evidence_id"])
            used.add(primary["evidence_id"])
            claim, strength = evaluate_claim(primary, profile)
            detail = _short(primary["detail"], 130)
            if strength != "unverified_or_missing" and detail and detail.strip(".。") != claim.strip(".。") and not claim_errors(detail, strength):
                body.append(detail)
            if strength != "unverified_or_missing":
                include_visuals = 1 if profile["content_policy"]["visual_depth"] == "primary_comparison" else 2
                visuals = [visual for visual in primary["visuals"] if visual["element_id"] not in visual_ids
                           and (visual["kind"] != "equation" or profile["content_policy"]["formula_depth"] == "technical")][:include_visuals]
        if strength == "unverified_or_missing":
            warnings.append(issue("claim_open", f"No acceptable verified statement for {role}.",
                                  slide_id=f"slide-{len(main) + 1:02}", evidence_id=identifiers[0] if identifiers else None))
        for secondary_role in arc:
            if secondary_role == role:
                continue
            companion = next((item for item in by_role[secondary_role] if item["evidence_id"] not in used), None)
            if companion:
                point, grade = evaluate_claim(companion, profile)
                if point != claim:
                    body.append(point)
                    identifiers.append(companion["evidence_id"])
                    used.add(companion["evidence_id"])
                    if grade == "unverified_or_missing":
                        warnings.append(issue("claim_open", f"Supporting narrative beat remains open: {secondary_role}.",
                                              evidence_id=companion["evidence_id"]))
        if context["mode"] == "conservative_extraction" and primary and strength != "unverified_or_missing":
            if role == "evidence" and len(visuals)<2:
                table = next((item for item in by_role[role] if item["evidence_id"] not in used
                              and item["visuals"] and item["visuals"][0]["kind"]=="table"), None)
                if table and len(by_role[role]) > sum(group[0]==role for group in groups):
                    visuals.extend(table["visuals"])
                    identifiers.append(table["evidence_id"])
                    used.add(table["evidence_id"])
            sibling = next((item for item in by_role[role] if item["evidence_id"] not in used
                            and item["source_id"]==primary["source_id"] and item["anchor"] and primary["anchor"]
                            and item["anchor"]["page"]==primary["anchor"]["page"]
                            and 0 <= item["anchor"]["line_start"]-primary["anchor"]["line_end"] <= 1
                            and item["claim"] != claim and len(item["claim"])<=100),None)
            if sibling and not body and sum(group[0]==role for group in groups)==1:
                point, grade = evaluate_claim(sibling, profile)
                if grade!="unverified_or_missing":
                    body.append(point)
                    identifiers.append(sibling["evidence_id"])
                    used.add(sibling["evidence_id"])
        terms_limit = 4 if profile["content_policy"]["term_density"] == "plain" else 1
        if len(body) < 3 and selected_terms < terms_limit:
            for term in context["terms"]:
                combined = " ".join((claim, *body, primary["claim"] if primary else ""))
                if term["term"] in combined and term["term"] not in definitions and selected_terms < terms_limit:
                    line = _short(f"{term['term']}：{term['definition']}" if language == "zh-CN" else
                                  f"{term['term']} means {term['definition']}", 105)
                    if line and not (numbers(line) - numbers(index[term["evidence_id"]]["quote"])):
                        body.append(line)
                        definitions.add(term["term"])
                        selected_terms += 1
                        if term["evidence_id"] not in identifiers:
                            identifiers.append(term["evidence_id"])
                        break
        source_label = " · ".join(filter(None, (_formatted_locator(index[key]) for key in identifiers[:2])))
        visual_ids.update(visual["element_id"] for visual in visuals)
        main.append({"slide_id": f"slide-{len(main) + 1:02}", "role": role, "arc_roles": arc, "is_backup": False,
                     "single_claim": claim, "evidence_strength": strength, "evidence_ids": identifiers,
                     "source_label": source_label, "body": body, "visuals": visuals,
                     "additional_claims": [{"evidence_id": key, "strength": evaluate_claim(index[key], profile)[1]}
                                           for key in identifiers[1:]], "notes": [], "qa_ids": []})
    _timeline(main, planned_seconds, budget["min_slide_seconds"], budget["max_slide_seconds"], profile)
    questions = [_question(topic, main, items, profile, offset) for offset, topic in enumerate(TOPICS, 1)]
    topic_order = {"group_progress": ("limitations", "assumptions", "mechanism", "data", "baselines"),
                   "thesis_defense": ("assumptions", "limitations", "mechanism", "baselines", "data"),
                   "funding_review": ("baselines", "limitations", "data", "assumptions", "mechanism"),
                   "conference_oral": ("baselines", "data", "limitations", "mechanism", "assumptions")}[profile["goal"]]
    by_topic = {row["topic"]: row for row in questions}
    for topic in topic_order[:backup_count]:
        row = by_topic[topic]
        ids = row["evidence_ids"]
        candidate = next((index[key] for key in ids if key not in used), None)
        candidate = candidate or (index[ids[0]] if ids else None)
        if candidate:
            claim, strength = evaluate_claim(candidate, profile)
            visuals = [visual for visual in candidate["visuals"] if visual["element_id"] not in visual_ids][:1]
            visual_ids.update(visual["element_id"] for visual in visuals)
        else:
            claim = localized(language, ("该追问仍有证据待核查", "The evidence for this question remains unverified"))
            strength, visuals = "unverified_or_missing", []
        slide_id = f"backup-{len(backup) + 1:02}"
        row["backup_slide_ids"].append(slide_id)
        source_label = " · ".join(filter(None, (_formatted_locator(index[key]) for key in ids[:2])))
        backup.append({"slide_id": slide_id, "role": "backup", "arc_roles": [], "is_backup": True,
                       "single_claim": claim, "evidence_strength": strength, "evidence_ids": ids,
                       "seconds": 0, "source_label": source_label, "visuals": visuals, "qa_ids": [row["qa_id"]],
                       "additional_claims": [],
                       "body": [row["question"], row["defense_boundary"]],
                       "notes": [], "backup_topic": topic})
    for slide in main:
        slide["qa_ids"] = [row["qa_id"] for row in questions if slide["slide_id"] in row["main_slide_ids"]]
        if not slide["qa_ids"]:
            fallback_topic = {"problem": "data", "insight": "assumptions", "method": "mechanism",
                              "evidence": "baselines", "limitations": "limitations", "conclusion": "limitations"}
            row = by_topic[fallback_topic[slide["role"]]]
            row["main_slide_ids"].append(slide["slide_id"])
            slide["qa_ids"].append(row["qa_id"])
    for offset, slide in enumerate(main):
        slide["notes"] = _talk_text(slide, main[offset + 1] if offset + 1 < len(main) else None, profile)
    for slide in backup:
        slide["notes"] = _talk_text(slide, None, profile)
    for slide in main+backup:
        if slide["evidence_ids"]:
            item = index[slide["evidence_ids"][0]]
            excerpt = normalize(item["quote"])
            if (item["anchor"] and slide["evidence_strength"] != "unverified_or_missing"
                    and excerpt not in [slide["single_claim"],*slide["body"]] and len(excerpt)<=240):
                slide["notes"].insert(1,localized(language,("原文核对 · ","Source context · "))+excerpt)
            else:
                slide["notes"].insert(1,localized(language,("材料定位 · ","Refer to "))+_formatted_locator(item))
    decisions = []
    for item in items:
        key = item["evidence_id"]
        primary_slides = [slide["slide_id"] for slide in main if key in slide["evidence_ids"]]
        backup_slides = [slide["slide_id"] for slide in backup if key in slide["evidence_ids"]]
        qa_ids = [row["qa_id"] for row in questions if key in row["evidence_ids"]]
        if item["strength"] == "unverified_or_missing":
            action = "defer_unverified"
            reason = item["missing_reason"] or "Evidence was explicitly marked unverified."
        elif primary_slides:
            action = "retain"
            reason = "Supports a selected narrative beat or on-page term explanation."
        elif backup_slides or qa_ids:
            action = "move_to_qa"
            reason = "Reserved for a likely question within the available main-talk time."
        else:
            action = "compress_or_omit"
            reason = "Lower-priority detail under the audience, time and slide constraints."
        decisions.append({"tradeoff_id": f"tradeoff-{len(decisions) + 1:03}", "evidence_id": key, "action": action,
                          "reason": reason, "source": _locator(item), "main_slide_ids": primary_slides,
                          "backup_slide_ids": backup_slides, "qa_ids": qa_ids})
        for visual in item["visuals"]:
            if visual["element_id"] not in visual_ids:
                decisions.append({"tradeoff_id": f"tradeoff-{len(decisions) + 1:03}", "evidence_id": key,
                                  "element_id": visual["element_id"], "action": "compress_or_omit",
                                  "reason": "Figure depth or visual space reserved for higher-priority evidence.",
                                  "source": _locator(item), "main_slide_ids": [], "backup_slide_ids": [], "qa_ids": qa_ids})
    for warning in context["uncertainty"]:
        if warning["kind"] == "visual_unverified":
            key = warning["evidence_id"]
            decisions.append({"tradeoff_id": f"tradeoff-{len(decisions) + 1:03}", "evidence_id": key,
                              "element_id": warning["element_id"], "action": "defer_unverified",
                              "reason": warning["message"], "source": _locator(index[key]),
                              "main_slide_ids": [], "backup_slide_ids": [],
                              "qa_ids": [row["qa_id"] for row in questions if key in row["evidence_ids"]]})
    metrics = {"main_slides": len(main), "backup_slides": len(backup), "total_slides": len(main) + len(backup),
               "requested_seconds": budget["duration_seconds"], "scheduled_seconds": planned_seconds,
               "unscheduled_seconds": budget["duration_seconds"] - planned_seconds,
               "merged_beats": [slide["arc_roles"] for slide in main if len(slide["arc_roles"]) > 1],
               "background_seconds": sum(slide["seconds"] for slide in main if slide["role"] in {"problem", "insight"}),
               "method_seconds": sum(slide["seconds"] for slide in main if slide["role"] == "method"),
               "method_slides": sum(slide["role"] == "method" for slide in main),
               "term_explanations": selected_terms}
    metrics["background_share"] = round(metrics["background_seconds"] / planned_seconds, 4)
    metrics["method_share"] = round(metrics["method_seconds"] / planned_seconds, 4)
    label = str(context["title"] or localized(language, ("学术汇报", "Research presentation")))
    return {"case_id": context["case"]["case_id"], "presentation_title": label,
            "language": language, "input_dir": str(context["input_dir"]),
            "preferred_layouts": profile["preferred_layouts"],
            "budget": budget, "metrics": metrics, "slides": main + backup, "uncertainty": warnings}, questions, decisions

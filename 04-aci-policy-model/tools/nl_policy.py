#!/usr/bin/env python
"""8-18 말로 요청 → 정책 변경 PR.

  "TN-3TIER 에서 app 이 db 레디스(6379)에 붙게 해줘"
   1 해석   : LLM(로컬 claude CLI)에 정책 요약 + 요청 → 정해진 JSON 변경안만 받음 (자유 편집 금지)
   2 검사   : 테넌트 · EPG · 필터 · 포트가 실제로 있는지, 애매하면 PR 없이 되물음
   3 편집   : policy/aci.yml 에 줄 단위로 끼워 넣음 (주석·형식 유지) → 다시 읽어 의도한 변경과 같은지 확인
   4 영향   : tools/impact.py (8-2) — 새로 열림 · 위험 표시
   5 PR     : origin/main 기준 별도 worktree 에서 브랜치 · 커밋 · push · gh pr create
              → GitHub Actions(8-7)가 시험 · 영향 · Batfish · 위험이면 risk-approved 라벨 요구
LLM 은 변경안을 '제안'만 한다. 병합은 사람이 한다.

사용: python tools/nl_policy.py "요청" [--dry-run] [--pr] [--yes]   (--yes: LLM 의 되물음을 보고도 진행)
결과: out/nl_policy.md (요청마다 덧붙임)
"""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
REPO = os.path.dirname(LAB8)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402

POLICY = os.path.join(LAB8, "policy", "aci.yml")
LOG = os.path.join(LAB8, "out", "nl_policy.md")
CLAUDE = os.environ.get("CLAUDE_BIN", "claude")
OPS = ("add_filter", "add_contract", "remove_contract")

PROMPT = """너는 데이터센터 정책 파일(ACI 식 EPG·계약)을 고치는 도우미다. 아래 정책 요약과 운영자 요청을 보고
JSON 객체 하나만 출력한다 (설명·코드 블록 없이).

형식:
{{"tenant": "<테넌트 이름>",
  "changes": [
    {{"op": "add_filter", "name": "<새 필터 이름, 소문자-하이픈>", "entries": [{{"proto": "tcp|udp|icmp", "ports": [<정수 또는 "시작-끝">]}}]}},
    {{"op": "add_contract", "name": "<consumer>-to-<provider>-<용도>", "consumer": "<EPG|외부 EPG|any>", "provider": "<EPG>", "filters": ["<필터 이름>"]}},
    {{"op": "remove_contract", "name": "<있는 계약 이름>"}}
  ],
  "summary_ko": "<무엇을 바꾸는지 한 문장>",
  "assumptions": ["<요청에 없어서 가정한 것>"],
  "unclear": null 또는 "<무엇이 애매한지, 운영자에게 물을 질문>"}}

규칙:
- 있는 필터로 되면 새로 만들지 않는다. 포트를 모르면 잘 알려진 포트를 쓰고 assumptions 에 적는다.
- 시작하는 쪽이 consumer, 받는 쪽(서버)이 provider.
- 테넌트나 EPG 를 특정할 수 없으면 changes 를 비우고 unclear 에 질문을 쓴다.
- op 는 add_filter, add_contract, remove_contract 만.

정책 요약:
{summary}

요청: {request}
"""


def summary(m):
    out = {}
    for t, tp in m.pol.items():
        out[t] = {"epgs": {e: nets for e, nets in (tp.get("epgs") or {}).items()},
                  "external_epgs": {x: d.get("prefixes") for x, d in (tp.get("external_epgs") or {}).items()},
                  "filters": tp.get("filters") or {},
                  "contracts": [f"{c['name']}: {c['consumer']} → {c['provider']} {c['filters']}" for c in tp.get("contracts") or []]}
    return json.dumps(out, ensure_ascii=False, indent=1)


def ask_llm(m, request):
    p = PROMPT.format(summary=summary(m), request=request)
    r = subprocess.run([CLAUDE, "-p", "--output-format", "text", p], capture_output=True, text=True, timeout=300)
    txt = r.stdout.strip()
    mm = re.search(r"\{.*\}", txt, re.S)
    if not mm:
        raise SystemExit(f"LLM 응답에서 JSON 을 못 찾음: {txt[:300]} {r.stderr[:200]}")
    return json.loads(mm.group(0))


# ---------------------------------------------------------------------
def check(m, plan):
    """변경안이 정책에 맞는지 (LLM 이 지어낸 이름·형식 거름)"""
    E = []
    t = plan.get("tenant")
    if t not in m.pol:
        return [f"테넌트 {t} 없음"]
    tp = m.pol[t]
    epgs = set(tp.get("epgs") or {}) | set(tp.get("external_epgs") or {}) | {"any"}
    filters = set(tp.get("filters") or {})
    contracts = {c["name"] for c in tp.get("contracts") or []}
    for ch in plan.get("changes") or []:
        op = ch.get("op")
        if op not in OPS:
            E.append(f"허용 안 된 동작 {op}")
        elif op == "add_filter":
            if ch["name"] in filters:
                E.append(f"필터 {ch['name']} 이미 있음")
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,30}", ch["name"]):
                E.append(f"필터 이름 형식 {ch['name']}")
            for en in ch.get("entries") or []:
                if en.get("proto") not in ("tcp", "udp", "icmp"):
                    E.append(f"proto {en.get('proto')}")
                for p in en.get("ports") or []:
                    if not re.fullmatch(r"\d{1,5}(-\d{1,5})?", str(p)) or any(int(x) > 65535 for x in str(p).split("-")):
                        E.append(f"포트 {p}")
            filters.add(ch["name"])
        elif op == "add_contract":
            for side in ("consumer", "provider"):
                if ch.get(side) not in epgs:
                    E.append(f"{side} {ch.get(side)} 는 EPG 가 아님 (있는 것: {sorted(epgs)})")
            for f in ch.get("filters") or []:
                if f not in filters:
                    E.append(f"필터 {f} 없음")
            if ch["name"] in contracts:
                E.append(f"계약 {ch['name']} 이미 있음")
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", ch["name"]):
                E.append(f"계약 이름 형식 {ch['name']}")
        elif op == "remove_contract" and ch.get("name") not in contracts:
            E.append(f"지울 계약 {ch.get('name')} 없음")
    return E


def _flow(v):
    return json.dumps(v, ensure_ascii=False).replace('"', "")


def _block(lines, start, indent):
    """start 다음 줄부터 들여쓰기 indent 이상인 줄들의 끝 번호"""
    end = start
    for i in range(start + 1, len(lines)):
        s = lines[i]
        if s.strip() == "" or s.lstrip().startswith("#"):
            continue
        if len(s) - len(s.lstrip()) < indent:
            break
        end = i
    return end


def edit_text(text, plan):
    """주석을 살린 채 줄 단위로 끼워 넣기"""
    lines = text.split("\n")
    t = plan["tenant"]
    ts = next(i for i, ln in enumerate(lines) if re.fullmatch(rf"  {re.escape(t)}:\s*(#.*)?", ln))
    te = _block(lines, ts, 4)
    for ch in plan["changes"]:
        if ch["op"] == "add_filter":
            fs = next(i for i in range(ts, te + 1) if re.fullmatch(r"    filters:\s*(#.*)?", lines[i]))
            fe = _block(lines, fs, 6)
            ents = ", ".join("{ proto: %s%s }" % (e["proto"], f", ports: [{', '.join(str(p) for p in e['ports'])}]"
                                                   if e.get("ports") else "") for e in ch["entries"])
            lines.insert(fe + 1, f"      {ch['name']}: [{ents}]   # 8-18 말로 요청")
            te += 1
        elif ch["op"] == "add_contract":
            cs = next(i for i in range(ts, te + 1) if re.fullmatch(r"    contracts:\s*(#.*)?", lines[i]))
            ce = _block(lines, cs, 6)
            lines.insert(ce + 1, f"      - {{ name: {ch['name']}, consumer: {ch['consumer']}, provider: {ch['provider']}, "
                                 f"filters: [{', '.join(ch['filters'])}] }}   # 8-18 말로 요청")
            te += 1
        elif ch["op"] == "remove_contract":
            i = next(i for i in range(ts, te + 1) if re.search(rf"name:\s*{re.escape(ch['name'])}\s*,", lines[i]))
            del lines[i]
            te -= 1
    return "\n".join(lines)


def expected_dict(raw, plan):
    import copy
    d = copy.deepcopy(raw)
    tp = d["policies"][plan["tenant"]]
    for ch in plan["changes"]:
        if ch["op"] == "add_filter":
            tp.setdefault("filters", {})[ch["name"]] = [
                {"proto": e["proto"], **({"ports": [int(p) if re.fullmatch(r"\d+", str(p)) else p for p in e["ports"]]}
                                         if e.get("ports") else {})} for e in ch["entries"]]
        elif ch["op"] == "add_contract":
            tp.setdefault("contracts", []).append({k: ch[k] for k in ("name", "consumer", "provider", "filters")})
        elif ch["op"] == "remove_contract":
            tp["contracts"] = [c for c in tp["contracts"] if c["name"] != ch["name"]]
    return d


# ---------------------------------------------------------------------
def git(*a, cwd=REPO, check=True):
    r = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit(f"git {' '.join(a)}: {r.stderr}")
    return r.stdout.strip()


def open_pr(request, plan, new_text, impact_md, risky):
    ts = datetime.datetime.now().strftime("%m%d-%H%M")
    br = f"nl/{plan['tenant'].lower()}-{ts}"
    git("fetch", "-q", "origin", "main")
    wt = tempfile.mkdtemp(prefix="l8nl-")
    git("worktree", "add", "-q", "-b", br, wt, "origin/main")
    try:
        base_pol = os.path.join(wt, "lab8_aci_policy", "policy", "aci.yml")
        base_text = open(base_pol).read()
        if base_text != open(POLICY).read():
            # main 의 정책이 로컬과 다르면 main 기준으로 다시 편집
            new_text = edit_text(base_text, plan)
        open(base_pol, "w").write(new_text)
        git("add", "lab8_aci_policy/policy/aci.yml", cwd=wt)
        msg = (f"lab8: 말로 요청한 정책 변경 — {plan['summary_ko']}\n\n요청: {request}\n\n"
               "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>")
        git("commit", "-q", "-m", msg, cwd=wt)
        git("push", "-q", "-u", "origin", br, cwd=wt)
        body = (f"## 요청\n> {request}\n\n## 해석 (LLM 제안)\n- {plan['summary_ko']}\n"
                + "".join(f"- 가정: {a}\n" for a in plan.get("assumptions") or [])
                + f"\n```json\n{json.dumps(plan['changes'], ensure_ascii=False, indent=1)}\n```\n\n"
                + ("> ⚠ 위험 표시가 있습니다. 검토 후 `risk-approved` 라벨을 붙여야 Actions 가 통과합니다.\n\n" if risky else "")
                + impact_md + "\n\n병합은 사람이 합니다. 병합 뒤 MFO 콘솔에서 배포.\n\n"
                + "🤖 Generated with [Claude Code](https://claude.com/claude-code)\n")
        r = subprocess.run(["gh", "pr", "create", "--draft", "--base", "main", "--head", br,
                            "--title", f"lab8 정책: {plan['summary_ko']}", "--body", body],
                           cwd=wt, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"gh pr create: {r.stderr}")
        return br, r.stdout.strip()
    finally:
        git("worktree", "remove", "--force", wt, check=False)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        raise SystemExit(__doc__)
    request = args[0]
    m = M.Model(POLICY)
    plan = json.loads(os.environ["NL_PLAN"]) if os.environ.get("NL_PLAN") else ask_llm(m, request)
    L = [f"## {datetime.datetime.now():%Y-%m-%d %H:%M} · 「{request}」", "",
         f"- 해석: {plan.get('summary_ko')}", f"- 변경안: `{json.dumps(plan.get('changes'), ensure_ascii=False)}`"]
    L += [f"- 가정: {a}" for a in plan.get("assumptions") or []]
    if not plan.get("changes") or (plan.get("unclear") and "--yes" not in sys.argv):
        L += [f"- **되물음 (PR 안 만듦): {plan.get('unclear')}**"]
        return _done(L)
    if plan.get("unclear"):
        L += [f"- 운영자가 질문을 보고 그대로 진행 (--yes): {plan['unclear']}"]
    E = check(m, plan)
    if E:
        L += ["- **변경안 거부 (정책과 안 맞음):**"] + [f"  - {e}" for e in E]
        return _done(L)
    old_text = open(POLICY).read()
    new_text = edit_text(old_text, plan)
    if yaml.safe_load(new_text) != expected_dict(yaml.safe_load(old_text), plan):
        L += ["- **편집 결과가 의도와 다름 — 중단**"]
        return _done(L)
    cand = os.path.join(LAB8, "policy", ".aci_nl.yml")
    open(cand, "w").write(new_text)
    try:
        ME, _ = M.validate(M.Model(cand))
        r = subprocess.run([sys.executable, os.path.join(HERE, "impact.py"), POLICY, cand, "--out",
                            os.path.join(LAB8, "out", "impact_nl.md")], capture_output=True, text=True, cwd=LAB8)
        impact_md = open(os.path.join(LAB8, "out", "impact_nl.md")).read()
    finally:
        os.remove(cand)
    code = r.returncode
    opened = re.findall(r"^\| .*새로 열림.*$|^- 새로 열림.*$", impact_md, re.M)
    L += [f"- 검사: 오류 {len(ME)}", f"- 영향 분석 종료 코드 {code} (0 통과 · 1 오류 · 2 위험)"]
    risks = re.findall(r"^- ⚠ (.*)$", impact_md, re.M)
    L += [f"  - ⚠ {x}" for x in risks]
    if ME or code == 1:
        L += ["- **판정: 거부 (정책 검사 오류)**"] + [f"  - {e}" for e in ME[:5]]
        return _done(L)
    diff = [ln for ln in new_text.split("\n") if "8-18 말로 요청" in ln]
    L += ["- 바뀐 줄:", "```yaml", *diff, "```"]
    if "--pr" in sys.argv and "--dry-run" not in sys.argv:
        br, url = open_pr(request, plan, new_text, impact_md, code == 2)
        L += [f"- **PR: {url}** (브랜치 `{br}`, draft){' — ⚠ risk-approved 라벨 필요' if code == 2 else ''}"]
    else:
        L += [f"- **판정: {'위험 — PR 을 만들면 risk-approved 라벨이 있어야 Actions 통과' if code == 2 else 'PR 만들 수 있음'}** (dry-run)"]
    return _done(L)


def _done(L):
    new = not os.path.exists(LOG)
    with open(LOG, "a") as f:
        if new:
            f.write("# 8-18 말로 요청 → 정책 변경 PR 기록\n\n")
        f.write("\n".join(L) + "\n\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()

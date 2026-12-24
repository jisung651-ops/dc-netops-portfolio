#!/usr/bin/env python
"""8-2 변경 전 영향 분석 — 배포 전에 "누가 누구와 새로 통하나"를 표로.

사용: python tools/impact.py policy/aci.yml policy/aci_change_example.yml [--out out/impact.md]
위험 표시가 하나라도 있으면 종료 코드 2 (CI 에서 승인 필요 표시로 쓸 수 있음)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
import model as M  # noqa: E402
import analysis as AN  # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else os.path.join(LAB8, "out", "impact.md")
    if "--out" in sys.argv:
        args.remove(out)
    old, new = M.Model(args[0]), M.Model(args[1])
    for label, m in (("지금", old), ("바꿀 것", new)):
        E, _ = M.validate(m)
        if E:
            print(f"{label} 정책 오류:", *E, sep="\n  ")
            sys.exit(1)
    d = AN.diff(old, new)
    md = AN.report_md(d, os.path.relpath(args[0], LAB8), os.path.relpath(args[1], LAB8))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w").write(md)
    print(md)
    sys.exit(2 if d["risks"] else 0)


if __name__ == "__main__":
    main()

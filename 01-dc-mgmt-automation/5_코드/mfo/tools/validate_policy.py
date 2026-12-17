#!/usr/bin/env python3
"""정책 파일 검사 — 배포 전에 번호 규칙·중복·사이트 오류를 걸러 낸다.

사용:  mfo/run validate [정책파일]          (기본 mfo/policy/tenants.yml)
       mfo/run validate --strict [정책파일]  (경고도 실패로 처리 — 실제 배포 직전용)
종료 코드: 0 통과 / 1 오류 있음 / 2 파일을 읽지 못함
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import policy as P  # noqa: E402

MFO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def main():
    ap = argparse.ArgumentParser(description="MFO 정책 파일 검사")
    ap.add_argument("file", nargs="?", default=os.path.join(MFO, "policy", "tenants.yml"))
    ap.add_argument("--strict", action="store_true", help="경고도 실패로 처리")
    ap.add_argument("-q", "--quiet", action="store_true", help="경고는 개수만 표시")
    a = ap.parse_args()

    try:
        pol = P.load_yaml(a.file)
    except (OSError, Exception) as e:  # YAML 문법 오류 포함
        print(f"[읽기 실패] {a.file}: {e}")
        return 2

    errors, warnings = P.validate(pol)
    nt = len(pol.get("tenants") or []) if isinstance(pol, dict) else 0
    nn = sum(len(t.get("networks") or []) for t in pol.get("tenants") or []) if isinstance(pol, dict) else 0
    print(f"검사 대상: {os.path.relpath(a.file)}  (테넌트 {nt}개, 네트워크 {nn}개)")

    for e in errors:
        print(f"  [오류] {e}")
    if a.quiet and warnings:
        print(f"  [경고] {len(warnings)}건 (-q 없이 실행하면 내용 표시)")
    else:
        for w in warnings:
            print(f"  [경고] {w}")

    fail = bool(errors) or (a.strict and bool(warnings))
    print(f"결과: {'실패' if fail else '통과'}  — 오류 {len(errors)}, 경고 {len(warnings)}"
          + ("  (--strict: 경고도 실패)" if a.strict and warnings and not errors else ""))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())

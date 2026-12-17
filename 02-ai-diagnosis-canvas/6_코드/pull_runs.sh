#!/bin/bash
# CENTRAL 의 진단 기록(runs/<id>/meta.json · events.jsonl · tools.jsonl)을 맥 records/runs/ 로 복사.
# 실습 서버가 사라진 뒤(12/23)에도 재생·문서 근거로 쓰려고. 장비 출력은 netmcp 가 비밀 줄을 가린 뒤라 그대로 보관.
set -euo pipefail
cd "$(dirname "$0")"
export SSHPASS='CHANGE_ME'
mkdir -p records/runs
rsync -az -e "sshpass -e ssh -o StrictHostKeyChecking=no" ubuntu@10.99.34.111:/opt/agentops/runs/ records/runs/
ls records/runs | grep -c . | xargs echo "기록 수:"

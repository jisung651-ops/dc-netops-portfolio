#!/bin/bash
# 맥 → CENTRAL(/opt/agentops) 배포. 코드 원본은 맥 git, 서버는 복사본.
# lab5 의 인벤토리·토폴로지는 읽기만 해서 data/ 로 복사한다.
set -euo pipefail
cd "$(dirname "$0")"
SRV=ubuntu@10.99.34.111
L5=../lab5_final_project
export SSHPASS='CHANGE_ME'
SSH="sshpass -e ssh -o StrictHostKeyChecking=no"
mkdir -p .stage/data
cp "$L5/mfo/inventory/devices.yml" "$L5/mgmt/zabbix/topology.yml" data/*.yml .stage/data/
rsync -az -e "$SSH" --exclude '__pycache__' netmcp agent canvas .stage/data "$SRV:/opt/agentops/"
rm -rf .stage
$SSH "$SRV" 'S() { echo "CHANGE_ME" | sudo -S -p "" "$@"; }
chmod +x /opt/agentops/agent/*.sh; cat > /opt/agentops/agent/mcp.json <<EOF
{"mcpServers": {"netmcp": {"command": "/opt/agentops/venv/bin/python", "args": ["/opt/agentops/netmcp/netmcp.py"],
 "env": {"AGENTOPS_HOME": "/opt/agentops", "PYTHONPATH": "/opt/agentops/netmcp"}}}}
EOF
cat > /tmp/agentops-canvas.service <<EOF
[Unit]
Description=AI 진단 캔버스 (lab6, :8090)
After=network-online.target mfo-console.service

[Service]
User=ubuntu
Environment=AGENTOPS_HOME=/opt/agentops HOME=/home/ubuntu PYTHONUNBUFFERED=1
ExecStart=/opt/agentops/venv/bin/python /opt/agentops/canvas/server.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
if ! cmp -s /tmp/agentops-canvas.service /etc/systemd/system/agentops-canvas.service; then
  S cp /tmp/agentops-canvas.service /etc/systemd/system/ && S systemctl daemon-reload && S systemctl enable -q agentops-canvas
fi
# 진단이 실행 중이면 재시작하지 않음 (실행이 끊김)
if pgrep -f "[c]laude -p" >/dev/null; then echo "진단 실행 중 → 캔버스 재시작 안 함 (끝난 뒤 sudo systemctl restart agentops-canvas)"; else S systemctl restart agentops-canvas; fi
echo 배포 끝'

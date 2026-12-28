"""패브릭 자동화: 의도 파일(fabric.yml) 하나로 PNETLab 위에 스파인·리프 EVPN/VXLAN 패브릭을 짓는다.

  model      의도 → 장비·주소·링크 계획 (제조사와 무관)
  platforms  제조사별 PNET 템플릿·인터페이스 이름·호환 이미지
  render     계획 → 단계별 설정 (templates/<플랫폼>/<단계>.j2)
  pnet       PNETLab API (랩·노드·링크·전원)
  term       텔넷 콘솔과 장비별 드라이버 (첫 부팅 · 설정 · show)
  verify     단계별 검증 (BGP · EVPN · VTEP · 호스트 ping)
  deploy     위를 묶은 순서: 랩 → 전원 → Day-0 → 언더레이 → 오버레이 → 테넌트 → 검증
"""

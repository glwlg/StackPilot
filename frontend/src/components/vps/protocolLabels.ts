export const protocolOptions = [
  { value: 'VLESS', label: 'VR' },
  { value: 'VLESS King', label: 'VR 443' },
  { value: 'Hysteria2', label: 'HY2' },
  { value: 'TUIC', label: 'TUIC' },
  { value: 'AnyTLS', label: 'AT' },
  { value: 'VMess', label: 'VM' },
  { value: 'Trojan', label: 'TR' },
]

const protocolLabels: Record<string, string> = {
  'vless': 'VR',
  'vless king': 'VR 443',
  'vless-reality-king': 'VR 443',
  'hysteria2': 'HY2',
  'hy2': 'HY2',
  'tuic': 'TUIC',
  'anytls': 'AT',
  'vmess': 'VM',
  'trojan': 'TR',
  'shadowsocks': 'SS',
}

const nodeLabels: Record<string, string> = {
  'vless-reality-king': 'VR 443',
  'vless-reality': 'VR',
  'vless-reality-warp': 'VR-W',
  'vless-grpc-reality': 'VR-GRPC',
  'vless-grpc-reality-warp': 'VR-GRPC-W',
  'vless-grpcr': 'VR-GRPC',
  'vless-grpcr-warp': 'VR-GRPC-W',
  'trojan-reality': 'TR',
  'trojan-reality-warp': 'TR-W',
  'hysteria2': 'HY2',
  'hysteria2-warp': 'HY2-W',
  'hysteria2-obfs': 'HY2-OBFS',
  'hysteria2-obfs-warp': 'HY2-OBFS-W',
  'vmess-ws': 'VM',
  'vmess-ws-warp': 'VM-W',
  'tuic-v5': 'TUIC',
  'tuic-v5-warp': 'TUIC-W',
  'anytls': 'AT',
  'anytls-warp': 'AT-W',
  'ss2022': 'SS22',
  'ss2022-warp': 'SS22-W',
  'ss': 'SS',
  'ss-warp': 'SS-W',
}

export function protocolLabel(value: unknown): string {
  const name = String(value || '')
  return protocolLabels[name.toLowerCase()] || name
}

export function nodeLabel(value: unknown): string {
  const name = String(value || '')
  return nodeLabels[name.toLowerCase()] || protocolLabel(name)
}

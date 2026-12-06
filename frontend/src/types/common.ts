export interface User {
  id: number
  email: string
  display_name: string
  role: string
  is_active: boolean
}

export interface MetricMap {
  [key: string]: number | string | null | undefined
}

export interface TcpNetworkCounters {
  established: number
  listening: number
  time_wait: number
  close_wait: number
  other: number
}

export interface NetworkInterfaceCounters {
  name: string
  bytes_recv: number
  bytes_sent: number
  drops_recv: number
  drops_sent: number
}

export interface NetworkSnapshot {
  sampled_at: number
  tcp: { ipv4: TcpNetworkCounters | null; ipv6: TcpNetworkCounters | null }
  udp: { ipv4: { sockets: number } | null; ipv6: { sockets: number } | null }
  interfaces: NetworkInterfaceCounters[] | null
}

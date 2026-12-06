export interface MaintenanceInstallConfig {
  node_name: string
  region_label: string
  sni: string
  protocols: string[]
  warp_enabled: boolean
  web_entry: string
  subscription_domain: string
  subscription_scheme: string
  expected_node_host: string
  template: string
}

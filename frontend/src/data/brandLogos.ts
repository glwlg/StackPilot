import type { SimpleIcon } from 'simple-icons'
import immichLogo from '@/assets/brand/immich.svg'
import teslamateLogo from '@/assets/brand/teslamate.svg'
import teslamateDarkLogo from '@/assets/brand/teslamate-dark.svg'
import giteaLogo from '@/assets/brand/gitea.svg'
import portainerLogo from '@/assets/brand/portainer.svg'
import portainerDarkLogo from '@/assets/brand/portainer-dark.svg'
import openlistLogo from '@/assets/brand/openlist.svg'
import zoraxyLogo from '@/assets/brand/zoraxy.svg'
import zoraxyDarkLogo from '@/assets/brand/zoraxy-dark.svg'
import glancesLogo from '@/assets/brand/glances.svg'
import glancesDarkLogo from '@/assets/brand/glances-dark.svg'
import onePanelLogo from '@/assets/brand/1panel.svg'
import onePanelDarkLogo from '@/assets/brand/1panel-dark.svg'
import cloudflaredLogo from '@/assets/brand/cloudflared.svg'
import milvusLogo from '@/assets/brand/milvus.svg'
import milvusDarkLogo from '@/assets/brand/milvus-dark.svg'
import vertLogo from '@/assets/brand/vert.png'
import nekoLogo from '@/assets/brand/neko.png'
import haproxyLogo from '@/assets/brand/haproxy.png'
import {
  siActualbudget,
  siAdguard,
  siAlist,
  siAppsmith,
  siAuthentik,
  siAuthelia,
  siBaserow,
  siBitwarden,
  siBookstack,
  siCaddy,
  siCalibreweb,
  siChangedetection,
  siClickhouse,
  siDocker,
  siDrone,
  siElasticsearch,
  siEclipsemosquitto,
  siEmby,
  siFireflyiii,
  siForgejo,
  siFreshrss,
  siGhost,
  siGitlab,
  siGrafana,
  siHarbor,
  siHedgedoc,
  siHomeassistant,
  siInfluxdb,
  siInvoiceninja,
  siJellyfin,
  siJenkins,
  siJitsi,
  siKeycloak,
  siListmonk,
  siMariadb,
  siMatomo,
  siMatrix,
  siMautic,
  siMattermost,
  siMinio,
  siMongodb,
  siMysql,
  siN8n,
  siNetdata,
  siNextcloud,
  siNginx,
  siNginxproxymanager,
  siNodered,
  siOpensearch,
  siOutline,
  siPassbolt,
  siPihole,
  siPlane,
  siPlausibleanalytics,
  siPlex,
  siPostgresql,
  siPrometheus,
  siPiwigo,
  siQbittorrent,
  siRabbitmq,
  siRedis,
  siRocketdotchat,
  siRoundcube,
  siSeafile,
  siSonarqubeserver,
  siSpeedtest,
  siSyncthing,
  siTailscale,
  siTraefikproxy,
  siTransmission,
  siUmami,
  siUptimekuma,
  siVaultwarden,
  siVikunja,
  siWallabag,
  siWatchtower,
  siWikidotjs,
  siWireguard,
  siWordpress,
  siZigbee2mqtt,
} from 'simple-icons'

export type BrandLogoAsset =
  | {
      type: 'image'
      src: string
      darkSrc?: string
      color: string
      rounded?: boolean
    }
  | {
      type: 'simple-icon'
      icon: SimpleIcon
    }

// Official full-color brand icons (isolated <img> assets with dedicated dark-mode contrast variants)
const officialImageLogos: Record<string, BrandLogoAsset> = {
  immich: { type: 'image', src: immichLogo, color: '#4250AF' },
  teslamate: { type: 'image', src: teslamateLogo, darkSrc: teslamateDarkLogo, color: '#363636' },
  tesla: { type: 'image', src: teslamateLogo, darkSrc: teslamateDarkLogo, color: '#363636' },
  gitea: { type: 'image', src: giteaLogo, color: '#609926' },
  portainer: { type: 'image', src: portainerLogo, darkSrc: portainerDarkLogo, color: '#13BEF9' },
  openlist: { type: 'image', src: openlistLogo, color: '#10B0EA' },
  zoraxy: { type: 'image', src: zoraxyLogo, darkSrc: zoraxyDarkLogo, color: '#2563EB' },
  glances: { type: 'image', src: glancesLogo, darkSrc: glancesDarkLogo, color: '#57CB6A' },
  '1panel': { type: 'image', src: onePanelLogo, darkSrc: onePanelDarkLogo, color: '#005EEB' },
  cloudflared: { type: 'image', src: cloudflaredLogo, color: '#F4811F' },
  cloudflare: { type: 'image', src: cloudflaredLogo, color: '#F4811F' },
  milvus: { type: 'image', src: milvusLogo, darkSrc: milvusDarkLogo, color: '#00A1EA' },
  vert: { type: 'image', src: vertLogo, color: '#F472B6' },
  neko: { type: 'image', src: nekoLogo, color: '#3B82F6', rounded: true },
  'neko-master': { type: 'image', src: nekoLogo, color: '#3B82F6', rounded: true },
  haproxy: { type: 'image', src: haproxyLogo, color: '#0C5FA8' },
}

const simpleIconLogos: Record<string, SimpleIcon> = {
  'actual-budget': siActualbudget,
  'adguard-home': siAdguard,
  alist: siAlist,
  appsmith: siAppsmith,
  authentik: siAuthentik,
  authelia: siAuthelia,
  baserow: siBaserow,
  bitwarden: siBitwarden,
  bookstack: siBookstack,
  caddy: siCaddy,
  'calibre-web': siCalibreweb,
  changedetection: siChangedetection,
  clickhouse: siClickhouse,
  docker: siDocker,
  'docker-registry': siDocker,
  drone: siDrone,
  elasticsearch: siElasticsearch,
  mosquitto: siEclipsemosquitto,
  emby: siEmby,
  'firefly-iii': siFireflyiii,
  forgejo: siForgejo,
  freshrss: siFreshrss,
  ghost: siGhost,
  gitlab: siGitlab,
  grafana: siGrafana,
  harbor: siHarbor,
  hedgedoc: siHedgedoc,
  'home-assistant': siHomeassistant,
  influxdb: siInfluxdb,
  'invoice-ninja': siInvoiceninja,
  jellyfin: siJellyfin,
  jenkins: siJenkins,
  jitsi: siJitsi,
  keycloak: siKeycloak,
  listmonk: siListmonk,
  mariadb: siMariadb,
  matomo: siMatomo,
  'matrix-synapse': siMatrix,
  mautic: siMautic,
  mattermost: siMattermost,
  minio: siMinio,
  mongodb: siMongodb,
  mysql: siMysql,
  n8n: siN8n,
  netdata: siNetdata,
  nextcloud: siNextcloud,
  nginx: siNginx,
  'nginx-proxy-manager': siNginxproxymanager,
  'node-red': siNodered,
  opensearch: siOpensearch,
  outline: siOutline,
  passbolt: siPassbolt,
  pihole: siPihole,
  plane: siPlane,
  plausible: siPlausibleanalytics,
  plex: siPlex,
  postgres: siPostgresql,
  postgresql: siPostgresql,
  prometheus: siPrometheus,
  piwigo: siPiwigo,
  qbittorrent: siQbittorrent,
  rabbitmq: siRabbitmq,
  redis: siRedis,
  'rocket-chat': siRocketdotchat,
  roundcube: siRoundcube,
  seafile: siSeafile,
  sonarqube: siSonarqubeserver,
  'speedtest-tracker': siSpeedtest,
  syncthing: siSyncthing,
  tailscale: siTailscale,
  traefik: siTraefikproxy,
  transmission: siTransmission,
  umami: siUmami,
  'uptime-kuma': siUptimekuma,
  vaultwarden: siVaultwarden,
  vikunja: siVikunja,
  wallabag: siWallabag,
  watchtower: siWatchtower,
  'wiki-js': siWikidotjs,
  wireguard: siWireguard,
  wordpress: siWordpress,
  zigbee2mqtt: siZigbee2mqtt,
}

function lookupExact(candidate: string): BrandLogoAsset | undefined {
  if (!candidate) return undefined
  if (officialImageLogos[candidate]) return officialImageLogos[candidate]
  const icon = simpleIconLogos[candidate]
  if (icon) return { type: 'simple-icon', icon }
  return undefined
}

export function brandLogoForKey(key: string, fallbackName?: string): BrandLogoAsset | undefined {
  const candidates = [key, fallbackName]
    .filter((value): value is string => Boolean(value && value.trim()))
    .flatMap((raw) => {
      const normalized = raw
        .trim()
        .toLowerCase()
        .replace(/^stackpilot-(?:app|compose)-/, '')
        .replace(/^compose-/, '')
        .replace(/^big-bear-/, '')
        .replace(/_/g, '-')
      const firstSegment = normalized.split(/[\s-]+/)[0] || ''
      return [normalized, firstSegment]
    })

  for (const candidate of candidates) {
    const found = lookupExact(candidate)
    if (found) return found
  }
  return undefined
}

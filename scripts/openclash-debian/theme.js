/* Presentation enhancements for the authenticated OpenClash iframe. */
(() => {
  const main = document.getElementById('maincontent')
  if (!main) return

  let lastHeight = 0
  function reportHeight() {
    const height = Math.ceil(main.getBoundingClientRect().bottom + window.scrollY + 24)
    if (height !== lastHeight) {
      lastHeight = height
      window.parent.postMessage({ type: 'stackpilot-openclash-size', height }, '*')
    }
  }

  function installSettingsShortcuts() {
    if (document.body.dataset.page !== 'admin-services-openclash-settings') return
    const settings = document.getElementById('cbi-debian_openclash_settings-settings')
    const section = settings?.parentElement
    if (!section || section.querySelector('.oc-settings-shortcuts')) return
    const dnsTab = section.querySelector('.cbi-tabmenu [data-tab="dns"] a')
    const trafficTab = section.querySelector('.cbi-tabmenu [data-tab="traffic"] a')
    if (!dnsTab || !trafficTab) return

    const shortcuts = document.createElement('aside')
    shortcuts.className = 'oc-settings-shortcuts'
    for (const [title, description, buttonText, tab] of [
      ['DNS 设置', '配置 DNS 模式。', '打开 DNS 设置', dnsTab],
      ['TUN 直连网段', '设置绕过代理的 IP 网段。', '查看直连网段', trafficTab],
    ]) {
      const card = document.createElement('section')
      const heading = document.createElement('h3')
      const text = document.createElement('p')
      const button = document.createElement('button')
      heading.textContent = title
      text.textContent = description
      button.type = 'button'
      button.textContent = buttonText
      button.addEventListener('click', () => tab.click())
      card.append(heading, text, button)
      shortcuts.append(card)
    }
    settings.after(shortcuts)
  }

  const resizeObserver = new ResizeObserver(reportHeight)
  const mutationObserver = new MutationObserver(() => {
    installSettingsShortcuts()
    reportHeight()
  })
  resizeObserver.observe(main)
  mutationObserver.observe(main, {
    attributes: true,
    attributeFilter: ['class', 'style', 'hidden', 'data-tab-active'],
    childList: true,
    subtree: true,
  })
  window.addEventListener('load', reportHeight)
  window.addEventListener('resize', reportHeight)
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') reportHeight()
  })
  window.addEventListener('pagehide', (event) => {
    if (!event.persisted) {
      resizeObserver.disconnect()
      mutationObserver.disconnect()
    }
  })
  installSettingsShortcuts()

  if (document.body.dataset.page === 'admin-services-openclash-config-subscribe') {
    const section = document.getElementById('cbi-openclash-config_subscribe')
    if (section) {
      function maskSubscriptionAddresses() {
        for (const textarea of section.querySelectorAll('tr.cbi-section-table-row textarea')) {
          if (textarea.dataset.stackpilotMasked) continue
          textarea.dataset.stackpilotMasked = 'true'
          textarea.classList.add('oc-address-input')
          textarea.hidden = true

          const masked = document.createElement('input')
          masked.type = 'password'
          masked.readOnly = true
          masked.className = 'oc-address-mask'
          masked.value = textarea.value
          masked.setAttribute('aria-label', '已隐藏的订阅地址')

          const button = document.createElement('button')
          button.type = 'button'
          button.className = 'oc-address-toggle'
          button.textContent = '显示'
          button.setAttribute('aria-label', '显示订阅地址')
          button.addEventListener('click', () => {
            const show = textarea.hidden
            if (!show) masked.value = textarea.value
            textarea.hidden = !show
            masked.hidden = show
            button.textContent = show ? '隐藏' : '显示'
            button.setAttribute('aria-label', show ? '隐藏订阅地址' : '显示订阅地址')
            if (show) textarea.focus()
            reportHeight()
          })
          textarea.after(masked, button)
        }
      }
      maskSubscriptionAddresses()
      new MutationObserver(maskSubscriptionAddresses).observe(section, { childList: true, subtree: true })
    }
  }
  reportHeight()
})()

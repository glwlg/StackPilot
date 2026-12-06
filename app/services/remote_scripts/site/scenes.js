(() => {
  const canvas = document.getElementById('scene-canvas')
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  const toggle = document.getElementById('scene-toggle')
  const clock = document.getElementById('scene-clock')
  const title = document.getElementById('scene-title')
  const number = document.getElementById('scene-number')
  const palettes = {
    dawn: { title: 'The quiet horizon', sky: ['#f2b49c', '#efdbc0', '#b1cfc4'], sun: '#ffe6bf', hills: ['#b8ada6', '#8ba9a0', '#5c837e', '#335e5b'], glow: '#ffdcb5' },
    coast: { title: 'Along the coast', sky: ['#a9d4d6', '#d5e6cf', '#f0d8a9'], sun: '#fff2c9', hills: ['#a5c4bd', '#78aaa8', '#508b8a', '#2d6b6b'], glow: '#fff1c6' },
    night: { title: 'After the last light', sky: ['#253357', '#505478', '#a18b9f'], sun: '#f6dec9', hills: ['#777e98', '#66758a', '#465e75', '#293f58'], glow: '#d9c9d4' },
  }
  const sceneNames = ['dawn', 'coast', 'night']
  let scene = 'dawn'
  let seed = 419
  const stars = Array.from({ length: 85 }, () => {
    seed = (seed * 1664525 + 1013904223) >>> 0
    const x = seed / 4294967296
    seed = (seed * 1664525 + 1013904223) >>> 0
    return [x, seed / 4294967296, 0.4 + (seed % 12) / 10]
  })
  let playing = !window.matchMedia('(prefers-reduced-motion: reduce)').matches
  let frame = 0
  let elapsed = 0
  let previous = 0

  function paint(seconds) {
    const p = palettes[scene]
    const w = canvas.width, h = canvas.height
    const sky = ctx.createLinearGradient(0, 0, 0, h)
    p.sky.forEach((color, i) => sky.addColorStop(i / 2, color))
    ctx.fillStyle = sky
    ctx.fillRect(0, 0, w, h)
    const sunX = w * .68, sunY = h * .34 + Math.sin(seconds / 12) * 3
    const glow = ctx.createRadialGradient(sunX, sunY, 12, sunX, sunY, 220)
    glow.addColorStop(0, p.glow + '88'); glow.addColorStop(1, p.glow + '00')
    ctx.fillStyle = glow; ctx.fillRect(0, 0, w, h)
    ctx.beginPath(); ctx.arc(sunX, sunY, scene === 'night' ? 29 : 42, 0, Math.PI * 2)
    ctx.fillStyle = p.sun; ctx.fill()
    if (scene === 'night') {
      stars.forEach(([x, y, radius], index) => {
        ctx.fillStyle = `rgba(255, 245, 228, ${.25 + .55 * Math.abs(Math.sin(seconds / 4 + index))})`
        ctx.beginPath(); ctx.arc(x * w, y * h * .55, radius, 0, Math.PI * 2); ctx.fill()
      })
    }
    for (let layer = 0; layer < p.hills.length; layer++) {
      const base = 300 + layer * 55
      ctx.beginPath(); ctx.moveTo(0, h)
      for (let x = 0; x <= w + 12; x += 12) {
        const drift = seconds * (2 + layer)
        const y = base + Math.sin((x + drift) / (120 + layer * 20) + layer) * (40 - layer * 5)
          + Math.sin((x + drift) / 55 + layer * 2) * 11
        ctx.lineTo(x, y)
      }
      ctx.lineTo(w, h); ctx.closePath(); ctx.fillStyle = p.hills[layer]; ctx.fill()
    }
    ctx.fillStyle = 'rgba(255,255,255,.25)'
    for (let i = 0; i < 22; i++) {
      const x = (i * 91 + seconds * (2 + i % 3)) % w
      const y = 70 + (i * 47 % 260) + Math.sin(seconds / 3 + i) * 8
      ctx.beginPath(); ctx.arc(x, y, i % 3 === 0 ? 2 : 1, 0, Math.PI * 2); ctx.fill()
    }
  }
  function animate(now) {
    if (!playing) return
    if (previous) elapsed += Math.min((now - previous) / 1000, .1)
    previous = now
    paint(elapsed)
    const seconds = Math.floor(elapsed)
    clock.textContent = `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`
    frame = requestAnimationFrame(animate)
  }
  function syncToggle() {
    toggle.textContent = playing ? 'Ⅱ' : '▶'
    toggle.setAttribute('aria-label', playing ? 'Pause animation' : 'Play animation')
  }
  toggle.addEventListener('click', () => {
    playing = !playing
    syncToggle()
    previous = 0
    cancelAnimationFrame(frame)
    if (playing) frame = requestAnimationFrame(animate)
  })
  document.querySelectorAll('[data-scene]').forEach((button) => {
    button.addEventListener('click', () => {
      scene = button.dataset.scene
      title.textContent = palettes[scene].title
      number.textContent = String(sceneNames.indexOf(scene) + 1).padStart(2, '0')
      document.querySelectorAll('[data-scene]').forEach((item) => {
        const active = item === button
        item.classList.toggle('active', active)
        item.setAttribute('aria-pressed', String(active))
      })
      paint(elapsed)
    })
  })
  document.addEventListener('visibilitychange', () => { previous = 0 })
  paint(0)
  syncToggle()
  if (playing) frame = requestAnimationFrame(animate)
})()

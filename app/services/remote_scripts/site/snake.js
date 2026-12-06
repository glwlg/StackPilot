(() => {
  const canvas = document.getElementById('snake-canvas')
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  const scoreNode = document.getElementById('snake-score')
  const bestNode = document.getElementById('snake-best')
  const message = document.getElementById('snake-message')
  const startButton = document.getElementById('snake-start')
  const size = 18
  const cell = canvas.width / size
  const directions = { up: [0, -1], right: [1, 0], down: [0, 1], left: [-1, 0] }
  let snake, direction, nextDirection, food, score, timer, state
  let best = 0
  try { best = Number(localStorage.getItem('nova-snake-best')) || 0 } catch {}
  bestNode.textContent = String(best)

  function placeFood() {
    const free = []
    for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
      if (!snake.some((part) => part[0] === x && part[1] === y)) free.push([x, y])
    }
    return free.length ? free[Math.floor(Math.random() * free.length)] : null
  }
  function draw() {
    ctx.fillStyle = '#eaf4ef'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.strokeStyle = '#dbece1'
    ctx.lineWidth = 1
    for (let i = 1; i < size; i++) {
      ctx.beginPath()
      ctx.moveTo(i * cell, 0); ctx.lineTo(i * cell, canvas.height)
      ctx.moveTo(0, i * cell); ctx.lineTo(canvas.width, i * cell)
      ctx.stroke()
    }
    if (food) {
      ctx.fillStyle = '#e98c66'
      ctx.beginPath()
      ctx.arc((food[0] + .5) * cell, (food[1] + .5) * cell, cell * .31, 0, Math.PI * 2)
      ctx.fill()
    }
    snake.forEach(([x, y], index) => {
      ctx.fillStyle = index === 0 ? '#176b5d' : '#48a57f'
      ctx.beginPath()
      ctx.roundRect(x * cell + 2, y * cell + 2, cell - 4, cell - 4, 6)
      ctx.fill()
    })
  }
  function reset() {
    clearInterval(timer)
    snake = [[8, 9], [7, 9], [6, 9]]
    direction = [1, 0]
    nextDirection = direction
    score = 0
    food = placeFood()
    scoreNode.textContent = '0'
    draw()
  }
  function finish(text) {
    clearInterval(timer)
    state = 'finished'
    message.textContent = text
    startButton.textContent = 'Play again'
  }
  function tick() {
    direction = nextDirection
    const head = [snake[0][0] + direction[0], snake[0][1] + direction[1]]
    const eating = food && head[0] === food[0] && head[1] === food[1]
    const collisionParts = eating ? snake : snake.slice(0, -1)
    if (head[0] < 0 || head[0] >= size || head[1] < 0 || head[1] >= size ||
        collisionParts.some((part) => part[0] === head[0] && part[1] === head[1])) {
      finish('Game over · score ' + score)
      return
    }
    snake.unshift(head)
    if (eating) {
      score += 1
      scoreNode.textContent = String(score)
      if (score > best) {
        best = score
        bestNode.textContent = String(best)
        try { localStorage.setItem('nova-snake-best', String(best)) } catch {}
      }
      food = placeFood()
      if (!food) { draw(); finish('Perfect game!'); return }
    } else snake.pop()
    draw()
  }
  function start() {
    if (state === 'running') {
      clearInterval(timer)
      state = 'paused'
      message.textContent = 'Paused'
      startButton.textContent = 'Resume'
      return
    }
    if (state !== 'paused') reset()
    state = 'running'
    message.textContent = ''
    startButton.textContent = 'Pause'
    timer = setInterval(tick, 140)
  }
  function turn(name) {
    const next = directions[name]
    if (state !== 'running' || !next || (next[0] === -direction[0] && next[1] === -direction[1])) return
    nextDirection = next
  }
  startButton.addEventListener('click', start)
  document.querySelectorAll('[data-snake-direction]').forEach((button) => {
    button.addEventListener('click', () => turn(button.dataset.snakeDirection))
  })
  window.addEventListener('keydown', (event) => {
    const keys = { ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right',
      w: 'up', s: 'down', a: 'left', d: 'right', W: 'up', S: 'down', A: 'left', D: 'right' }
    if (!keys[event.key] || state !== 'running') return
    event.preventDefault()
    turn(keys[event.key])
  })
  let touch = null
  canvas.addEventListener('touchstart', (event) => {
    const point = event.changedTouches[0]
    touch = [point.clientX, point.clientY]
  }, { passive: true })
  canvas.addEventListener('touchend', (event) => {
    if (!touch) return
    const point = event.changedTouches[0]
    const dx = point.clientX - touch[0]
    const dy = point.clientY - touch[1]
    if (Math.max(Math.abs(dx), Math.abs(dy)) > 20) {
      turn(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'down' : 'up'))
    }
    touch = null
  }, { passive: true })
  reset()
  state = 'ready'
})()

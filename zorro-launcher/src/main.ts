import { invoke } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'
import { open } from '@tauri-apps/plugin-dialog'
import { appendCapped, exitMessage, parseBudget } from './logic.ts'

type Console = 'series-s' | 'series-x'
interface Settings { coreExe: string; gameExe: string; console: Console; cardBudgetMb: number | null }
interface Problem { field: keyof Settings; message: string }
interface Snapshot { settings: Settings; problems: Problem[]; running: boolean; version: string; logsDir: string }
type CoreEvent =
  | { line: { stream: 'stdout' | 'stderr'; text: string } }
  | { exit: { code: number | null } }

const MAX_LOG_LINES = 2000
const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T

const form = $<HTMLFormElement>('settings')
const fields = {
  coreExe: $<HTMLInputElement>('coreExe'),
  gameExe: $<HTMLInputElement>('gameExe'),
  console: $<HTMLSelectElement>('console'),
  cardBudgetMb: $<HTMLInputElement>('cardBudgetMb'),
}
const playButton = $<HTMLButtonElement>('play')
const statusText = $('status')
const savedText = $('saved')
const logView = $('log')
const logPath = $('log-path')

let running = false
let problems: Problem[] = []
let logLines: HTMLSpanElement[] = []

function showProblems(list: Problem[], budgetInvalid = false) {
  problems = list
  for (const el of document.querySelectorAll<HTMLElement>('[data-error]')) {
    const field = el.dataset.error!
    const own = list.filter(p => p.field === field).map(p => p.message)
    if (field === 'cardBudgetMb' && budgetInvalid) own.unshift('Escribe un número entre 2048 y 65536, o déjalo vacío.')
    el.textContent = own.join(' ')
    fields[field as keyof typeof fields].setAttribute('aria-invalid', String(own.length > 0))
  }
  refresh(budgetInvalid)
}

function refresh(budgetInvalid = false) {
  const ready = problems.length === 0 && !budgetInvalid
  playButton.textContent = running ? 'Detener' : 'Jugar'
  playButton.classList.toggle('stop', running)
  playButton.disabled = !running && !ready
  for (const el of Object.values(fields)) el.disabled = running
  for (const b of form.querySelectorAll('button')) b.disabled = running
  if (running) statusText.textContent = 'Jugando…'
  else if (!ready) statusText.textContent = 'Completa la configuración'
  else if (statusText.textContent === 'Jugando…' || statusText.textContent === 'Completa la configuración') statusText.textContent = ''
}

function readForm(): Settings | 'invalid-budget' {
  const budget = parseBudget(fields.cardBudgetMb.value)
  if (budget === 'invalid') return 'invalid-budget'
  return {
    coreExe: fields.coreExe.value.trim(),
    gameExe: fields.gameExe.value.trim(),
    console: fields.console.value as Console,
    cardBudgetMb: budget,
  }
}

async function save() {
  const settings = readForm()
  if (settings === 'invalid-budget') {
    showProblems(problems.filter(p => p.field !== 'cardBudgetMb'), true)
    return
  }
  try {
    showProblems(await invoke<Problem[]>('save_settings', { settings }))
    savedText.textContent = 'Guardado.'
    setTimeout(() => (savedText.textContent = ''), 1500)
  } catch (error) {
    savedText.textContent = `No se pudo guardar: ${error}`
  }
}

function addLog(text: string, kind: 'stdout' | 'stderr' | 'zorro') {
  const line = document.createElement('span')
  line.className = kind
  line.textContent = text + '\n'
  const atBottom = logView.scrollTop + logView.clientHeight >= logView.scrollHeight - 4
  logLines = appendCapped(logLines, line, MAX_LOG_LINES)
  logView.append(line)
  while (logView.childElementCount > logLines.length) logView.firstElementChild?.remove()
  if (atBottom) logView.scrollTop = logView.scrollHeight
}

async function pick(field: 'coreExe' | 'gameExe') {
  const chosen = await open({
    multiple: false,
    directory: false,
    title: field === 'coreExe' ? 'Elige el núcleo' : 'Elige el ejecutable del juego',
    filters: [{ name: 'Ejecutables', extensions: ['exe'] }, { name: 'Todos los archivos', extensions: ['*'] }],
  })
  if (typeof chosen === 'string') {
    fields[field].value = chosen
    await save()
  }
}

async function togglePlay() {
  playButton.disabled = true
  try {
    if (running) {
      await invoke('stop')
      return
    }
    logView.replaceChildren()
    logLines = []
    const path = await invoke<string>('play')
    running = true
    logPath.textContent = path
    addLog(`Log de esta sesión: ${path}`, 'zorro')
    statusText.textContent = ''
  } catch (error) {
    statusText.textContent = String(error)
  } finally {
    refresh()
  }
}

async function start() {
  const snap = await invoke<Snapshot>('snapshot')
  $('version').textContent = `v${snap.version}`
  fields.coreExe.value = snap.settings.coreExe
  fields.gameExe.value = snap.settings.gameExe
  fields.console.value = snap.settings.console
  fields.cardBudgetMb.value = snap.settings.cardBudgetMb?.toString() ?? ''
  logPath.textContent = snap.logsDir
  running = snap.running
  showProblems(snap.problems)

  await listen<CoreEvent>('core-line', ({ payload }) => {
    if ('line' in payload) addLog(payload.line.text, payload.line.stream)
  })
  await listen<CoreEvent>('core-exit', ({ payload }) => {
    if (!('exit' in payload)) return
    running = false
    const message = exitMessage(payload.exit.code)
    addLog(message, 'zorro')
    statusText.textContent = message
    refresh()
  })

  form.addEventListener('change', () => void save())
  form.addEventListener('submit', e => e.preventDefault())
  for (const button of form.querySelectorAll<HTMLButtonElement>('[data-pick]')) {
    button.addEventListener('click', () => void pick(button.dataset.pick as 'coreExe' | 'gameExe'))
  }
  playButton.addEventListener('click', () => void togglePlay())
}

start().catch(error => {
  statusText.textContent = `No se pudo abrir la configuración: ${error}`
})

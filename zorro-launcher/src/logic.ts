// Lógica sin DOM ni Tauri, para poder probarla con node --test.

export const MIN_BUDGET_MB = 2048
export const MAX_BUDGET_MB = 65536

/** Campo vacío = sin límite. Acepta "8192" o "8.192"; cualquier otra cosa es inválida. */
export function parseBudget(input: string): number | null | 'invalid' {
  const text = input.trim().replace(/\./g, '')
  if (text === '') return null
  if (!/^\d+$/.test(text)) return 'invalid'
  const mb = Number(text)
  return mb >= MIN_BUDGET_MB && mb <= MAX_BUDGET_MB ? mb : 'invalid'
}

/** Mantiene las últimas `max` líneas, para que una sesión larga no congele la ventana. */
export function appendCapped<T>(lines: T[], line: T, max: number): T[] {
  lines.push(line)
  if (lines.length > max) lines.splice(0, lines.length - max)
  return lines
}

export function exitMessage(code: number | null): string {
  if (code === 0) return 'El juego se cerró normalmente.'
  if (code === null) return 'Se detuvo el juego.'
  const hex = (code >>> 0).toString(16).toUpperCase().padStart(8, '0')
  return `El núcleo terminó con un error (código ${code}, 0x${hex}). Revisa el log.`
}

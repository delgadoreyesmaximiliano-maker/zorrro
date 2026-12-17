import assert from 'node:assert/strict'
import test from 'node:test'
import { appendCapped, exitMessage, parseBudget } from '../src/logic.ts'

test('el límite de VRAM acepta vacío, números y separador de miles', () => {
  assert.equal(parseBudget(''), null)
  assert.equal(parseBudget('   '), null)
  assert.equal(parseBudget('8192'), 8192)
  assert.equal(parseBudget(' 8.192 '), 8192)
  assert.equal(parseBudget('2048'), 2048)
  assert.equal(parseBudget('65536'), 65536)
})

test('el límite de VRAM rechaza texto, decimales y valores fuera de rango', () => {
  for (const bad of ['abc', '8 GB', '-8192', '8192,5', '1e4', '2047', '65537']) {
    assert.equal(parseBudget(bad), 'invalid', bad)
  }
})

test('el log conserva solo las últimas líneas', () => {
  const lines = []
  for (let i = 0; i < 5; i++) appendCapped(lines, i, 3)
  assert.deepEqual(lines, [2, 3, 4])
})

test('los códigos de salida se explican en español y en hexadecimal', () => {
  assert.equal(exitMessage(0), 'El juego se cerró normalmente.')
  assert.equal(exitMessage(null), 'Se detuvo el juego.')
  assert.match(exitMessage(-1073740791), /0xC0000409/)
  assert.match(exitMessage(3), /código 3, 0x00000003/)
})

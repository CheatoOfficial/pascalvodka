import type { Language } from './types'

/**
 * This fork is English-only: the launcher UI, the documentation and the
 * release notes ship in English. The selector stays so existing configs
 * with another language fall back cleanly.
 */
export const LAUNCHER_LANGUAGES: readonly [Language, string][] = [['en', 'English']]

let language: Language = 'en'

export function setLanguage(_value: unknown): Language {
  language = 'en'
  document.documentElement.lang = language
  return language
}

export function getLanguage(): Language {
  return language
}

/** English-only launcher: returns the source string unchanged. */
export function t(source: string, ...args: (string | number)[]): string {
  return args.length ? source.replace(/\{(\d+)\}/g, (key, index) => String(args[Number(index)] ?? key)) : source
}

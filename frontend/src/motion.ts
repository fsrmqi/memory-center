import type { ObjectDirective } from 'vue'

const arrival = new WeakMap<HTMLElement, Animation>()
const closing = new WeakMap<HTMLDialogElement, Promise<void>>()

function motionPreference() {
  return window.matchMedia('(prefers-reduced-motion: reduce)')
}

function respectPreference(animation: Animation, preference: MediaQueryList) {
  function update() {
    if (preference.matches) animation.cancel()
  }
  preference.addEventListener('change', update)
  const cleanup = () => preference.removeEventListener('change', update)
  void animation.finished.then(cleanup, cleanup)
}

function timing(element: HTMLElement, duration: string, easing: string) {
  const style = getComputedStyle(element)
  const value = style.getPropertyValue(duration).trim()
  const durationMs = parseFloat(value) * (value.endsWith('ms') ? 1 : 1000)
  return { duration: Number.isFinite(durationMs) ? durationMs : 0, easing: style.getPropertyValue(easing).trim() || 'ease-out' }
}

function stop(element: HTMLElement) {
  arrival.get(element)?.cancel()
  arrival.delete(element)
}

function animateArrival(element: HTMLElement) {
  const preference = motionPreference()
  if (preference.matches || typeof element.animate !== 'function') return
  const previous = arrival.get(element) ? getComputedStyle(element) : null
  const start = { opacity: previous?.opacity || '.72', translate: previous?.translate || '0 3px' }
  stop(element)
  const animation = element.animate(
    [start, { opacity: 1, translate: 'none' }],
    timing(element, '--motion-standard', '--motion-enter'),
  )
  arrival.set(element, animation)
  respectPreference(animation, preference)
  animation.onfinish = () => {
    if (arrival.get(element) === animation) arrival.delete(element)
  }
}

const activeHeading = new WeakMap<HTMLElement, HTMLElement>()

/** 页面与阅读区只在实际对象改变时出现，保持相同节点的焦点和滚动状态。 */
export const vArrive: ObjectDirective<HTMLElement> = {
  mounted(element, binding) {
    if (!binding.arg) animateArrival(element)
  },
  updated(element, binding) {
    if (binding.value === binding.oldValue) return
    if (binding.arg !== 'heading') {
      animateArrival(element)
      return
    }
    const heading = element.querySelector<HTMLElement>('.page-title h1')
    const previous = activeHeading.get(element)
    if (previous && previous !== heading) stop(previous)
    if (heading) {
      activeHeading.set(element, heading)
      animateArrival(heading)
    }
  },
  beforeUnmount(element) {
    stop(activeHeading.get(element) || element)
  },
}

export function dialogIsClosing(dialog?: HTMLDialogElement | null) {
  return !!dialog && closing.has(dialog)
}

export function closeDialog(dialog?: HTMLDialogElement | null): Promise<void> {
  if (!dialog?.open) return Promise.resolve()
  const pending = closing.get(dialog)
  if (pending) return pending
  const preference = motionPreference()
  if (preference.matches || typeof dialog.animate !== 'function') {
    dialog.close()
    return Promise.resolve()
  }
  const style = getComputedStyle(dialog)
  const start = { opacity: style.opacity, scale: style.scale, translate: style.translate }
  dialog.dataset.motionClosing = ''
  const exit = dialog.animate(
    [start, { opacity: 0, scale: .985, translate: '0 3px' }],
    { ...timing(dialog, '--motion-fast', '--motion-exit'), fill: 'forwards' },
  )
  respectPreference(exit, preference)
  const done = exit.finished.catch(() => {}).then(() => {
    if (dialog.open) dialog.close()
    exit.cancel()
    delete dialog.dataset.motionClosing
    closing.delete(dialog)
  })
  closing.set(dialog, done)
  return done
}

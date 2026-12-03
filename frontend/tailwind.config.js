/**
 * Colours are CSS custom properties rather than literals so the whole app can
 * flip between light and dark from one place. Every scale below is defined in
 * index.css twice — once on :root, once on [data-theme='dark'] — and the `ink`
 * scale deliberately *inverts* between them: ink-50 is the faintest surface and
 * ink-900 the strongest text in both themes, so existing markup re-themes
 * without being rewritten.
 *
 * The `<alpha-value>` placeholder is what lets `bg-ink-900/60` keep working.
 */
const token = (name) => `rgb(var(--${name}) / <alpha-value>)`

const scale = (prefix, steps) =>
  Object.fromEntries(steps.map((s) => [s, token(`${prefix}-${s}`)]))

const STEPS = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ['class', '[data-theme="dark"]'],
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        ink: scale('ink', STEPS),
        brand: scale('brand', STEPS),
        //: Page background, card surface, and the raised surface inside a card.
        page: token('page'),
        surface: token('surface'),
        raised: token('raised'),
        sidebar: token('sidebar'),
        hairline: token('hairline'),
        // Per-metric accents. Deliberately near-monochrome: orange is the only
        // saturated hue, the rest are desaturated so a screen of seven cards
        // reads as one palette rather than a paint chart. They stay distinct
        // enough to tell four chart lines apart.
        views: scale('views', [50, 400, 500, 600]),
        reachc: scale('reachc', [50, 400, 500, 600]),
        engage: scale('engage', [50, 400, 500, 600]),
        profile: scale('profile', [50, 400, 500, 600]),
        follow: scale('follow', [50, 400, 500, 600]),
        watch: scale('watch', [50, 400, 500, 600]),
      },
      fontFamily: {
        sans: ['Inter var', 'Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        // Headings and big numbers. A geometric sans, the way every social
        // platform sets its own UI. Falls back to the system UI stack, which is
        // itself geometric enough that a blocked request still looks right.
        display: ['Plus Jakarta Sans', 'Inter var', 'Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        // Kept for identifiers and code, where fixed width earns its place.
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },

      /*
       * The type scale. Every step carries its own line-height and tracking,
       * because the right pair changes with size.
       *
       * Tracking runs tighter than a typical dashboard's: social UI sets its
       * headlines and counts nearly touching, which is a large part of why they
       * read as confident rather than administrative. Small text stays at zero —
       * tightening body copy only hurts legibility.
       */
      fontSize: {
        'display-xl': ['2.625rem', { lineHeight: '1.08', letterSpacing: '-0.035em' }],
        'display-lg': ['2.125rem', { lineHeight: '1.12', letterSpacing: '-0.032em' }],
        display: ['1.75rem', { lineHeight: '1.16', letterSpacing: '-0.03em' }],
        title: ['1.25rem', { lineHeight: '1.3', letterSpacing: '-0.024em' }],
        heading: ['1rem', { lineHeight: '1.4', letterSpacing: '-0.018em' }],
        // Counts. The tightest tracking in the scale — a follower number set
        // loose looks like a spreadsheet cell.
        'metric-lg': ['1.875rem', { lineHeight: '1.05', letterSpacing: '-0.04em' }],
        metric: ['1.5rem', { lineHeight: '1.05', letterSpacing: '-0.036em' }],
        'metric-sm': ['1.0625rem', { lineHeight: '1.2', letterSpacing: '-0.028em' }],
        body: ['0.9375rem', { lineHeight: '1.6', letterSpacing: '0' }],
        'body-sm': ['0.8125rem', { lineHeight: '1.55', letterSpacing: '0' }],
        caption: ['0.75rem', { lineHeight: '1.45', letterSpacing: '0' }],
        // Sentence case, not all-caps — so no extra tracking to unjam letters.
        label: ['0.75rem', { lineHeight: '1.35', letterSpacing: '-0.006em' }],
      },
      borderRadius: {
        // The reference design leans on generous corners; cards use `xl2`.
        xl2: '1.25rem',
        xl3: '1.75rem',
      },
      boxShadow: {
        card: '0 1px 2px 0 rgb(0 0 0 / 0.04), 0 1px 3px 0 rgb(0 0 0 / 0.06)',
        pop: '0 12px 32px -8px rgb(0 0 0 / 0.28)',
        lift: '0 10px 30px -12px rgb(0 0 0 / 0.45), 0 2px 6px -2px rgb(0 0 0 / 0.12)',
        glow: '0 0 0 1px rgb(var(--brand-500) / 0.35), 0 8px 28px -10px rgb(var(--brand-500) / 0.45)',
      },
      keyframes: {
        'fade-up': { '0%': { opacity: 0, transform: 'translateY(6px)' }, '100%': { opacity: 1, transform: 'none' } },
        shimmer: { '100%': { transform: 'translateX(100%)' } },
        // A card settling into place — used with a per-card delay so a row of
        // stats arrives in sequence rather than all at once.
        rise: {
          '0%': { opacity: 0, transform: 'translateY(14px) scale(.985)' },
          '100%': { opacity: 1, transform: 'none' },
        },
        'ping-soft': {
          '0%': { transform: 'scale(1)', opacity: '.55' },
          '70%,100%': { transform: 'scale(2.4)', opacity: '0' },
        },
        sweep: { '0%': { transform: 'translateX(-120%)' }, '100%': { transform: 'translateX(220%)' } },
        'bar-grow': { '0%': { transform: 'scaleX(0)' }, '100%': { transform: 'scaleX(1)' } },
        // Ring gauges draw themselves by animating stroke-dashoffset to 0.
        'ring-draw': { '0%': { strokeDashoffset: 'var(--circ)' }, '100%': { strokeDashoffset: 'var(--offset)' } },
      },
      animation: {
        'fade-up': 'fade-up .28s cubic-bezier(.2,.8,.3,1) both',
        shimmer: 'shimmer 1.6s infinite',
        rise: 'rise .45s cubic-bezier(.16,1,.3,1) both',
        'ping-soft': 'ping-soft 2s cubic-bezier(0,0,.2,1) infinite',
        sweep: 'sweep 1.4s ease-in-out infinite',
        'bar-grow': 'bar-grow .7s cubic-bezier(.16,1,.3,1) both',
        'ring-draw': 'ring-draw 1s cubic-bezier(.16,1,.3,1) both',
      },
    },
  },
  plugins: [],
}

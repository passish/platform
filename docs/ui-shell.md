# Application shell

The default application now uses the [registry UI](registry-ui.md). The evidence below records the earlier #6 foundation slice; its presentation-only fixture view remains available solely in development. It is not evidence for the registry API integration.

Foundation evidence for [#6](https://github.com/passish/platform/issues/6), supporting [#14](https://github.com/passish/platform/issues/14) and prerequisite to [#16](https://github.com/passish/platform/issues/16). This is a bounded implementation slice of [O170 / REQ-0170](requirements/o157-o170.md#o170), BC18, D063/D091. The opportunity retains its P06 planning assignment; this foundation work does not change acceptance or establish the independent V008 experiment.

## Structure and boundaries

`apps/web/src/App.svelte` composes the nine workspace links, product context and honest foundation placeholders. `workspaces.ts` owns their labels and descriptions. `ui/ThemeSwitch.svelte` wraps the official Skeleton switch. `style.css` imports Skeleton, Tailwind and Cerberus, then maps semantic app background, panel, text, muted, border and focus tokens for both themes. Native labelled selects need no additional component suite. Breakpoints at 55rem and 35rem switch the sidebar to three and two columns; selectors wrap independently and controls have a minimum 44px height.

`scope.ts` is a presentation input for the optional historical fixture view, not a wire contract or authorization decision. In that view, organization selection exposes only its supplied products and always clears the product. Empty organizations disable product selection. Loading and error states remove selectors and visible stale context; a later successful input requires selection again. Selection remains in memory through workspace navigation and browser history, and resets on page reload. All nine workspaces remain available. Production now uses the registry client instead of this disconnected presentation input.

The registry feature maps reviewed DTOs into view state, cancels requests and rejects late responses after scope changes, clears dependent history, and relies on server authorization. See its separate evidence and integration limits; the #6 checks below do not verify persistence or real permissions. No new architecture decision or validation status is implied by the foundation checks.

## Reproduction

Run frozen `make bootstrap`, then `make web`; use the loopback URL Vite actually reports. In development only, append `?shell-fixture=ready`, `loading`, `empty` or `error`. Ready provides Sample Studio with Sample Shop and Sample Booking, plus Empty Studio to exercise clearing and empty-product behavior. Unknown fixture names leave the disconnected default. These deterministic values describe UI presentation only, not the independent acceptance applications tracked in #2.

`main.ts` dynamically imports `dev/shell-fixtures.ts` only when `import.meta.env.DEV` is true. The production build eliminates this import and the synthetic values. Previewing a production build with the same query must use the registry client; it cannot opt into fixtures. No credentials, real organizations or live targets are involved in the historical fixture view.

## Evidence and limits

Local checks used Python 3.15.3, uv 0.13.15 and pinned Bun 1.4.5 with frozen locks. The host default Bun 1.3.5 rejected lockfile version 2; `npm exec --yes --package=bun@1.4.5 -- make bootstrap` succeeded without changing the lock. `make check` passed: Ruff, ty, boundaries/privacy/docs checks, 37 Python tests, frontend lint/format/types, 11 web tests, five client tests, production build and strict Zensical/link verification. DOM tests cover all routes, unknown hashes, scope switching and clearing, failure/recovery, state announcements and theme switching. Axe semantic checks disable color contrast because jsdom has no layout.

Orca browser checks exercised 1440×1000 desktop and 390×844 mobile viewports. Tab then Enter activated the skip link and focused main. Each of the nine links was focused and activated with Enter at both widths, with matching `aria-current`, destination focus and no horizontal overflow. Browser Back restored History and destination focus at each width. Product selection and organization clearing were exercised, and loading/empty/error rendered without selectors. The Skeleton theme control was operated by keyboard in both viewports. Screenshots retain the synthetic presentation; theme and viewport changes are browser evidence, not cross-browser certification.

Screenshots are retained locally under ignored `dist/ui-shell-evidence/` as review artifacts, outside the documentation publication tree. They are intentionally not tracked: the repository public-content checker currently requires every tracked file to be UTF-8 text. Capture names and SHA-256 digests:

| Capture | SHA-256 |
|---|---|
| `desktop-dark.png` | `039b2347d587faa9f46ca0f9ff95871f39a0dc721a7ea53d11446ee981adf25c` |
| `desktop-light.png` | `1737577e6babf372fdd3bc8e8bb844197d745523e79febb3f68ef93add348353` |
| `empty.png` | `8a7b595c623d286a53461a439e41ed6c334e6fe453066ce5358de3ef54116ee9` |
| `error.png` | `b9722fba2ae2f23133fc41f970097cf1270d814d534bb1fac7b302606006e9e0` |
| `loading.png` | `507e6ab9247954a74fdf4112387548f05dc58017a0dc36cac924b3618e64e565` |
| `mobile-dark.png` | `1b08ebbfbac0657f448fc41b2163ddd5933fa49a84ed27bcda12445f0612ac04` |
| `mobile-light.png` | `5d3fda15e00b1ea5d98ddf0543e47f46a4462a2048fff278fa5b6345d58b52a4` |

Screen-reader announcements, measured contrast, other browser engines, real API latency/authorization, persisted selection and integrated registration remain untested. No graphs are implemented, so graph alternatives are not applicable here. This change is reversible by reverting the shell commit; it changes no persisted data. Maintainer acceptance and the broader O170 and V008 validation remain separate from these checks.

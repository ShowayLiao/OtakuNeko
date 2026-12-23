// Source: NekoMeow-Title-Motion.zip -> svg/B-orbit-light.svg
// Uses CSS custom properties (--nm-ink, --nm-word, --nm-star, --nm-state) so
// the same inline SVG adapts seamlessly to light/dark themes and custom colors.
export const NEKO_WORDMARK_ORBIT = `<svg xmlns="http://www.w3.org/2000/svg" width="874" height="158" viewBox="-2 18 874 158" role="img" aria-label="NekoMeow">
  <title>NekoMeow</title>
  <style>
    .nmr-orbit-progress{transform-origin:0px 0px;animation:nmr-orbit-progress 1.6s linear 0s infinite both;animation-play-state:var(--nm-state,running)}
    @keyframes nmr-orbit-progress{0%{transform:rotate(-80deg)}100%{transform:rotate(280deg)}}
    .nmr-orbit-inactive{display:none}
    .nmr-orbit-pulse{transform-origin:797.5px 71.4px;animation:nmr-orbit-pulse 1.6s ease-in-out 0s infinite both;animation-play-state:var(--nm-state,running)}
    @keyframes nmr-orbit-pulse{0%,100%{transform:scale(.92)}35%{transform:scale(1.1) rotate(12deg)}}
    @media (prefers-reduced-motion:reduce){.nmr-orbit-root g{animation:none!important}.nmr-orbit-inactive{display:inline}.nmr-orbit-active{display:none}}
  </style>
  <g class="nmr-orbit-root">
    <g fill="#20212B" style="fill:var(--nm-ink,#20212B)"><path transform="translate(53 115) rotate(-7.5)" d="M-42 32V-2C-42 -29 -24 -45 0 -45S42 -29 42 -2V32A10 10 0 0 1 22 32V-1C22 -18 13 -26.5 0 -26.5S-22 -18 -22 -1V32A10 10 0 0 1 -42 32Z"/>
    <path transform="translate(152 104) rotate(-5.5)" d="M-21.5 9C-18 21 -8 28 4 27C13 26.5 19 24 24 20C33 13 43 26 35 33C27 40 16 44 3 44C-24 44 -43 26 -43 0C-43 -25 -25 -44 0 -44C24 -44 40 -27 41 -4C41 1 37 4.5 31 5ZM-23 -6L21.5 -9.5C18.5 -21 10 -28 -1.5 -27.5C-13.5 -27 -21.5 -18.5 -23 -6Z"/>
    <path transform="translate(246 97) rotate(-3.5)" d="M-38 -59A10 10 0 0 1 -18 -59V-3L14 -38C23 -48 37 -35 28 -25L6 -2L32 27C41 37 26 50 17 39L-8 11L-18 21V32A10 10 0 0 1 -38 32Z"/>
    <path transform="translate(331 92) rotate(-2)" d="M43.5 0C43.5 25 25 44 0 44S-43.5 25 -43.5 0S-25 -44 0 -44S43.5 -25 43.5 0ZM23.5 0C23.5 -15 13.5 -25.5 0 -25.5S-23.5 -15 -23.5 0S-13.5 25.5 0 25.5S23.5 15 23.5 0Z"/></g>
    <g fill="#2C70FF" style="fill:var(--nm-word,#2C70FF)"><path transform="translate(453 91) rotate(0.7)" d="M-62 32C-64 2 -62 -28 -57 -49Q-54 -61 -42 -55C-32 -51 -22 -42 -14 -34Q0 -37 14 -34C22 -42 32 -51 42 -55Q54 -61 57 -49C62 -28 64 2 62 32A10 10 0 0 1 42 32C43 9 43 -11 40 -30Q30 -24 22 -16Q19 -13 13 -14Q0 -16 -13 -14Q-19 -13 -22 -16Q-30 -24 -40 -30C-43 -11 -43 9 -42 32A10 10 0 0 1 -62 32ZM-25 5a7 7 0 0 1 14 0v9a7 7 0 0 1 -14 0ZM11 5a7 7 0 0 1 14 0v9a7 7 0 0 1 -14 0Z"/>
    <path transform="translate(572 95) rotate(3)" d="M-21.5 9C-18 21 -8 28 4 27C13 26.5 19 24 24 20C33 13 43 26 35 33C27 40 16 44 3 44C-24 44 -43 26 -43 0C-43 -25 -25 -44 0 -44C24 -44 40 -27 41 -4C41 1 37 4.5 31 5ZM-23 -6L21.5 -9.5C18.5 -21 10 -28 -1.5 -27.5C-13.5 -27 -21.5 -18.5 -23 -6Z"/>
    <g class="nmr-orbit-inactive"><path transform="translate(668 102) rotate(5)" d="M43.5 0C43.5 25 25 44 0 44S-43.5 25 -43.5 0S-25 -44 0 -44S43.5 -25 43.5 0ZM23.5 0C23.5 -15 13.5 -25.5 0 -25.5S-23.5 -15 -23.5 0S-13.5 25.5 0 25.5S23.5 15 23.5 0Z"/></g><g class="nmr-orbit-active"><g transform="translate(668 102) rotate(5)" fill="none" stroke="#2C70FF" style="stroke:var(--nm-word,#2C70FF)" stroke-linecap="round" stroke-width="19.5"><circle r="34" opacity="0.28"/><g class="nmr-orbit-progress"><circle r="34" stroke-dasharray="134 80" stroke-dashoffset="134"/><circle cx="34" r="9.75" stroke="none" fill="#FFE28C" style="fill:var(--nm-star,#FFE28C)"/></g></g></g>
    <path transform="translate(792 113) rotate(7.5)" d="M-66 -31C-67 -45 -47 -46 -46 -33C-44 -6 -44 25 -26 25C-15 25 -10 14 -10 -1A10 10 0 0 1 10 -1C10 14 15 25 26 25C44 25 44 -6 46 -33C47 -46 67 -45 66 -31C63 6 61 44 27 44C15 44 6 38 0 29C-6 38 -15 44 -27 44C-61 44 -63 6 -66 -31Z"/></g>
    <g fill="#FFE28C" style="fill:var(--nm-star,#FFE28C)"><g class="nmr-orbit-pulse"><g transform="translate(797.48 71.36) rotate(7.5)"><path d="M-2.5 -58Q0 -64 2.5 -58C5.5 -50 8 -47.5 16 -44.5Q22 -42 16 -39.5C8 -36.5 5.5 -34 2.5 -26Q0 -20 -2.5 -26C-5.5 -34 -8 -36.5 -16 -39.5Q-22 -42 -16 -44.5C-8 -47.5 -5.5 -50 -2.5 -58Z" transform="translate(0 42)"/></g></g></g>
  </g>
</svg>`;

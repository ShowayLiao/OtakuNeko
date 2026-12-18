/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** "http" switches to the real same-origin Inspector API; anything else uses fixtures. */
  readonly VITE_INSPECTOR_API?: "fixture" | "http";
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

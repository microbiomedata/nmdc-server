// Plugins
import Components from 'unplugin-vue-components/vite'
import Vue from '@vitejs/plugin-vue'
import Vuetify, { transformAssetUrls } from 'vite-plugin-vuetify'
import Fonts from 'unplugin-fonts/vite'
import { sentryVitePlugin } from '@sentry/vite-plugin'

// Utilities
import { defineConfig } from 'vite'
import { fileURLToPath, URL } from 'node:url'

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [
    Vue({
      template: { transformAssetUrls },
    }),
    // https://github.com/vuetifyjs/vuetify-loader/tree/master/packages/vite-plugin#readme
    Vuetify({
      autoImport: true,
      styles: {
        configFile: 'src/styles/settings.scss',
      },
    }),
    Components({
      dts: 'src/components.d.ts',
    }),
    Fonts({
      custom: {
        families: [],
        // Disable the fetching of fonts until they are actually needed. While this might slow down
        // the appearance of text that uses a font for the first time, it spares modern web browsers
        // from downloading the fonts in a bunch of fallback formats they will never utilize.
        preload: false,
      },
      fontsource: {
        families: [
          {
            name: 'Roboto',
            // Note: We omit `100` (thin), `300` (light), and `900` (black) because we don't use
            //       then within our application.
            weights: [400, 500, 700],
            // Only load latin fonts (no Cyrillic, Greek, Vietnamese, Math, or Symbols).
            subset: 'latin',
            styles: ['normal', 'italic'],
          },
        ],
      },
    }),
    // The Sentry Vite Plugin uploads source maps to Sentry during the Vite app build process.
    //
    // Quote from the Sentry docs (linked below):
    //
    // > Place the Sentry Vite plugin after all other plugins in your plugins array. This ensures
    // > source maps are generated correctly and tree-shaking doesn't remove Sentry's instrumentation.
    //
    // Reference: https://docs.sentry.io/platforms/javascript/guides/vue/sourcemaps/uploading/vite/
    //
    sentryVitePlugin({
      org: "microbiomedata",
      project: "nmdc-frontend-vue",
      authToken: process.env.SENTRY_AUTH_TOKEN,
      release: {
        name: process.env.VITE_APP_SENTRY_RELEASE_NAME || 'unknown',
      },
    }),
  ],
  optimizeDeps: {
    exclude: [
      'vuetify',
    ],
  },
  define: { 'process.env': {} },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('src', import.meta.url)),
    },
    extensions: [
      '.js',
      '.json',
      '.jsx',
      '.mjs',
      '.ts',
      '.tsx',
      '.vue',
    ],
  },
  server: {
    host: '127.0.0.1',
    port: 8081,
    proxy: {
      '/api': {
        target: 'http://localhost:8000/',
      },
      '/static': {
        target: 'http://localhost:8000/',
      },
      '/auth': {
        target: 'http://localhost:8000',
      },
    },
  },
  css: {
    preprocessorOptions: {
      scss: {
        silenceDeprecations: ["color-functions", "global-builtin", "import", "slash-div"]
      }
    }
  },
  build: {
    sourcemap: 'hidden'
  }
})

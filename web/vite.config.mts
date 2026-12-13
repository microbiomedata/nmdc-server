// Plugins
import Components from 'unplugin-vue-components/vite'
import Vue from '@vitejs/plugin-vue'
import Vuetify, { transformAssetUrls } from 'vite-plugin-vuetify'
import Fonts from 'unplugin-fonts/vite'
import { sentryVitePlugin } from '@sentry/bundler-plugins/vite'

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
        // Disable the fetching of fonts until they are actually needed by the app.
        // 
        // Note: This makes a _big_ impact on how many font files the web browser fetches! Without
        //       this, web browsers would immediately download both (a) fonts in formats that the
        //       web browser will never use, such as legacy formats, (b) font weights that the app
        //       never uses, and (c) fonts whose purpose is to enable the use of characters outside
        //       of the Latin subset. In practice, setting `preload: false` decreases the number of
        //       font files fetched when visiting the home page, from 196 (4.6 MB) down to 4 (466 KB).
        //
        //       Fetching the fonts in group (b) could be _permanently_ prevented by setting
        //       `weights` (within the `fontsource.families[0]` block below) to only contain the
        //       weights the app actually uses. However, since developers may make the app use
        //       additional weights over time (we have not discussed it), I am opting to not remove
        //       weights from the list below; so that the app _can_ still fetch them if needed.
        // 
        //       Similarly, fetching the fonts in group (c) could be _permanently_ prevented by setting
        //       `subset: "latin"` (within the `fontsource.families[0]` block below); but I haven't
        //       confirmed that the product owner is OK with the app being unable to render other
        //       subsets (e.g. Cyrillic, Greek, Vietnamese, Math, Symbols) and so I'm achieving it
        //       this way instead. This way, should part of the app require such a subset, the app
        //       will still fetch that subset when the user accesses that part of the app.
        //
        // Docs: https://www.npmjs.com/package/unplugin-fonts
        //
        preload: false,
      },
      fontsource: {
        families: [
          {
            name: 'Roboto',
            weights: [100, 300, 400, 500, 700, 900],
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

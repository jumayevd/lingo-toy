// Native extras for the Android app, exposed to web/app.js as window.LingoNative.
// Bundled into www/native.js by scripts/build-web.mjs; the website never loads it.

import { SystemBars, SystemBarsStyle } from "@capacitor/core";
import { App } from "@capacitor/app";
import { Haptics, ImpactStyle, NotificationType } from "@capacitor/haptics";
import { SplashScreen } from "@capacitor/splash-screen";

const darkQuery = matchMedia("(prefers-color-scheme: dark)");

// Status and navigation bar icons that stay readable on the app's warm light / dark background.
function themeBars() {
  SystemBars.setStyle({ style: darkQuery.matches ? SystemBarsStyle.Dark : SystemBarsStyle.Light }).catch(() => {});
}

window.LingoNative = {
  haptic(kind) {
    const done = kind === "success"
      ? Haptics.notification({ type: NotificationType.Success })
      : Haptics.impact({ style: kind === "light" ? ImpactStyle.Light : ImpactStyle.Medium });
    done.catch(() => {});
  },

  // handler() returns true when the app handled Back itself (closed a dialog, left a lesson).
  onBack(handler) {
    App.addListener("backButton", () => {
      if (!handler()) App.minimizeApp();
    });
  },

  ready() {
    themeBars();
    SplashScreen.hide({ fadeOutDuration: 300 }).catch(() => {});
  },
};

darkQuery.addEventListener("change", themeBars);

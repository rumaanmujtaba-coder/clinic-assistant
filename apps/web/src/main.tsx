import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import "./theme/fonts";
import "./theme/tokens.css";
import "./theme/palettes.css";
import "./theme/base.css";
import "./components/components.css";
import "./pages/pages.css";
import "./components/app.css";
import { App } from "./App";
import { AuthProvider } from "./auth/AuthProvider";
import { I18nProvider } from "./i18n/I18nProvider";
import { applyPalette, loadPalette } from "./theme/palette";

applyPalette(loadPalette()); // before the first paint, so the colours never flash

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <I18nProvider>
        <AuthProvider>
          <App />
        </AuthProvider>
      </I18nProvider>
    </BrowserRouter>
  </StrictMode>,
);

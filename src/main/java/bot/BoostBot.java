package bot;

import com.microsoft.playwright.Browser;
import com.microsoft.playwright.BrowserContext;
import com.microsoft.playwright.BrowserType;
import com.microsoft.playwright.Page;
import com.microsoft.playwright.Playwright;
import com.microsoft.playwright.Response;
import com.microsoft.playwright.options.WaitUntilState;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;

/**
 * Bot en LECTURE SEULE : il ouvre les pages publiques "cotes boostees" des bookmakers,
 * sans compte et sans identifiant, et enregistre ce qu'il voit dans le dossier data/.
 * Il ne clique sur rien (ni cote, ni coupon, ni bandeau cookies) et ne saisit rien.
 *
 * Fichiers produits pour chaque source (id = nom dans sources.json) :
 *   data/<id>.txt          texte visible de la page
 *   data/<id>.png          capture d'ecran (pour voir un blocage eventuel)
 *   data/<id>-state.json   donnees JSON embarquees dans la page, si le site en a
 *   data/<id>-xhr-N.json   reponses JSON du site qui parlent de "boost"
 *   data/status.json       resume du passage (heure, statut HTTP, blocage, tailles)
 */
public class BoostBot {

    static final Path DATA = Paths.get("data");
    static final int MAX_TEXT = 300_000;          // caracteres de texte gardes par page
    static final int MAX_JSON = 2_000_000;        // taille max d'une reponse JSON gardee
    static final int MAX_XHR_PAR_PAGE = 25;
    static final String USER_AGENT =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            + "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

    record Source(String id, String book, String url, String xhr) {}

    public static void main(String[] args) throws Exception {
        List<Source> sources = lireSources(Paths.get("sources.json"));
        viderDossierData();

        ZonedDateTime maintenant = ZonedDateTime.now(ZoneId.of("Europe/Paris"));
        StringBuilder status = new StringBuilder();
        status.append("{\n  \"run_at_paris\": ").append(q(maintenant.format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)))
              .append(",\n  \"sources\": [\n");

        try (Playwright pw = Playwright.create()) {
            Browser browser = pw.chromium().launch(new BrowserType.LaunchOptions().setHeadless(true));
            for (int i = 0; i < sources.size(); i++) {
                String ligne = lireUneSource(browser, sources.get(i));
                status.append("    ").append(ligne).append(i < sources.size() - 1 ? ",\n" : "\n");
            }
            browser.close();
        }

        // Cotes d'exchange (back/lay) via l'API publique de Smarkets, sans compte.
        try {
            Exchanges.lireSmarkets(DATA);
        } catch (Exception e) {
            System.out.println("Smarkets : " + e);
        }

        status.append("  ]\n}\n");
        Files.writeString(DATA.resolve("status.json"), status.toString(), StandardCharsets.UTF_8);
        System.out.println(status);
    }

    /** Ouvre une page, attend qu'elle se remplisse, enregistre texte + capture + JSON. */
    static String lireUneSource(Browser browser, Source s) {
        String finalUrl = "";
        String titre = "";
        int http = -1;
        int texteLen = 0;
        int nbJson = 0;
        boolean state = false;
        String erreur = "";
        String blocage = "";
        List<String> urlsJson = new ArrayList<>();

        BrowserContext ctx = browser.newContext(new Browser.NewContextOptions()
                .setLocale("fr-FR")
                .setTimezoneId("Europe/Paris")
                .setUserAgent(USER_AGENT)
                .setViewportSize(1366, 900));
        try {
            Page page = ctx.newPage();
            List<Response> reponses = Collections.synchronizedList(new ArrayList<>());
            page.onResponse(r -> {
                String type = r.request().resourceType();
                String ct = r.headers().getOrDefault("content-type", "");
                if ((type.equals("xhr") || type.equals("fetch")) && ct.contains("json")) {
                    reponses.add(r);
                }
            });

            Response rep = page.navigate(s.url(), new Page.NavigateOptions()
                    .setTimeout(45_000)
                    .setWaitUntil(WaitUntilState.DOMCONTENTLOADED));
            if (rep != null) http = rep.status();

            // Laisse le site charger ses cotes, puis descend la page pour le contenu "lazy".
            page.waitForTimeout(8_000);
            page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)");
            page.waitForTimeout(3_000);
            page.evaluate("() => window.scrollTo(0, 0)");

            finalUrl = page.url();
            titre = page.title();

            Object txt = page.evaluate("() => document.body ? document.body.innerText : ''");
            String texte = txt == null ? "" : txt.toString();
            if (texte.length() > MAX_TEXT) texte = texte.substring(0, MAX_TEXT);
            texteLen = texte.length();
            Files.writeString(DATA.resolve(s.id() + ".txt"),
                    "SOURCE: " + s.book() + " | " + s.url() + "\nURL FINALE: " + finalUrl
                    + "\nTITRE: " + titre + "\n\n" + texte, StandardCharsets.UTF_8);

            page.screenshot(new Page.ScreenshotOptions().setPath(DATA.resolve(s.id() + ".png")));

            // Donnees JSON embarquees dans la page (Winamax, sites Next.js, Nuxt...).
            Object etat = page.evaluate("() => { const o = window.PRELOADED_STATE || window.__PRELOADED_STATE__"
                    + " || window.__NEXT_DATA__ || window.__NUXT__ || window.__INITIAL_STATE__;"
                    + " try { return o ? JSON.stringify(o) : ''; } catch (e) { return ''; } }");
            String etatJson = etat == null ? "" : etat.toString();
            if (!etatJson.isEmpty() && etatJson.length() < 10_000_000) {
                Files.writeString(DATA.resolve(s.id() + "-state.json"), etatJson, StandardCharsets.UTF_8);
                state = true;
            }

            // Reponses JSON du site : on garde celles qui contiennent un des mots du champ "xhr"
            // de sources.json (par defaut "boost").
            String[] mots = s.xhr().toLowerCase(Locale.ROOT).split("\\|");
            List<Response> copie;
            synchronized (reponses) { copie = new ArrayList<>(reponses); }
            for (Response r : copie) {
                urlsJson.add(r.url());
                if (nbJson >= MAX_XHR_PAR_PAGE) continue;
                String corps;
                try { corps = r.text(); } catch (Exception e) { continue; }
                if (corps == null || corps.length() > MAX_JSON) continue;
                String bas = (r.url() + corps).toLowerCase(Locale.ROOT);
                boolean garder = false;
                for (String mot : mots) if (!mot.isBlank() && bas.contains(mot)) garder = true;
                if (garder) {
                    nbJson++;
                    Files.writeString(DATA.resolve(s.id() + "-xhr-" + nbJson + ".json"),
                            "// " + r.url() + "\n" + corps, StandardCharsets.UTF_8);
                }
            }

            blocage = detecterBlocage(http, titre, texte);
        } catch (Exception e) {
            erreur = e.getClass().getSimpleName() + ": " + premiereLigne(e.getMessage());
        } finally {
            ctx.close();
        }

        return "{\"id\": " + q(s.id()) + ", \"book\": " + q(s.book()) + ", \"url\": " + q(s.url())
                + ", \"final_url\": " + q(finalUrl) + ", \"http\": " + http + ", \"title\": " + q(titre)
                + ", \"text_chars\": " + texteLen + ", \"state_json\": " + state
                + ", \"boost_json_files\": " + nbJson + ", \"json_responses_seen\": " + urlsJson.size()
                + ", \"blocked_hint\": " + q(blocage) + ", \"error\": " + q(erreur) + "}";
    }

    static String detecterBlocage(int http, String titre, String texte) {
        String t = (titre + " " + (texte.length() > 3000 ? texte.substring(0, 3000) : texte)).toLowerCase(Locale.ROOT);
        if (http == 403 || http == 429) return "HTTP " + http;
        String[] signes = {"access denied", "accès refusé", "captcha", "cloudflare", "are you a robot",
                "êtes-vous un robot", "not available in your country", "pas disponible dans votre pays",
                "restricted", "request blocked", "attention required"};
        for (String m : signes) if (t.contains(m)) return m;
        if (texte.trim().length() < 200) return "page presque vide";
        return "";
    }

    static List<Source> lireSources(Path fichier) throws IOException {
        String json = Files.readString(fichier, StandardCharsets.UTF_8);
        Matcher objets = Pattern.compile("\\{[^{}]*\\}").matcher(json);
        List<Source> liste = new ArrayList<>();
        while (objets.find()) {
            String o = objets.group();
            String id = champ(o, "id"), book = champ(o, "book"), url = champ(o, "url"), xhr = champ(o, "xhr");
            if (id != null && book != null && url != null) liste.add(new Source(id, book, url, xhr == null ? "boost" : xhr));
        }
        if (liste.isEmpty()) throw new IllegalStateException("sources.json vide ou mal ecrit");
        return liste;
    }

    static String champ(String objet, String nom) {
        Matcher m = Pattern.compile("\"" + nom + "\"\\s*:\\s*\"([^\"]*)\"").matcher(objet);
        return m.find() ? m.group(1) : null;
    }

    /** Efface les fichiers du passage precedent pour ne jamais lire de vieilles donnees. */
    static void viderDossierData() throws IOException {
        Files.createDirectories(DATA);
        try (Stream<Path> fichiers = Files.list(DATA)) {
            for (Path f : (Iterable<Path>) fichiers::iterator) {
                if (!f.getFileName().toString().equals(".gitkeep")) Files.deleteIfExists(f);
            }
        }
    }

    static String premiereLigne(String s) {
        if (s == null) return "";
        int i = s.indexOf('\n');
        return i < 0 ? s : s.substring(0, i);
    }

    /** Met une chaine entre guillemets JSON. */
    static String q(String s) {
        if (s == null) s = "";
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"' -> b.append("\\\"");
                case '\\' -> b.append("\\\\");
                case '\n' -> b.append("\\n");
                case '\r' -> b.append("\\r");
                case '\t' -> b.append("\\t");
                default -> {
                    if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
                    else b.append(c);
                }
            }
        }
        return b.append('"').toString();
    }
}

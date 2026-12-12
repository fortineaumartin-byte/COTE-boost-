package bot;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * Lecture SEULE des cotes publiques de l'exchange Smarkets (aucun compte, aucun pari).
 * Smarkets publie ses prix back/lay sans connexion. Ils servent de reference pour Orbitx.
 *
 * Fichiers produits :
 *   data/smarkets-events.json     evenements a venir (foot, tennis, MMA) sur ~40 h
 *   data/smarkets-markets.json    marches de ces evenements
 *   data/smarkets-contracts.json  issues de chaque marche (noms)
 *   data/smarkets-quotes.json     carnet d'ordres : "offers" = on peut BACK, "bids" = on peut LAY
 *                                 prix en points de base : 5000 = 50 % = cote 2,00
 *   data/smarkets-status.json     ce qui a marche ou non
 */
public class Exchanges {

    static final String API = "https://api.smarkets.com/v3";
    static final ObjectMapper JSON = new ObjectMapper();
    static final HttpClient HTTP = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(20))
            .followRedirects(HttpClient.Redirect.NORMAL)
            .build();
    static final int MAX_EVENTS = 400;
    static final StringBuilder LOG = new StringBuilder();

    public static void main(String[] args) throws Exception {
        lireSmarkets(BoostBot.DATA);
    }

    static void lireSmarkets(Path data) throws Exception {
        Files.createDirectories(data);
        String max = Instant.now().plus(40, ChronoUnit.HOURS).truncatedTo(ChronoUnit.SECONDS).toString();
        String maxParam = URLEncoder.encode(max.replace("Z", ""), StandardCharsets.UTF_8);

        // 1) Evenements : plusieurs formes de requete, on garde la premiere qui renvoie des evenements.
        String[] essais = {
            "/events/?state=upcoming&type_domain=football&type_domain=tennis&type_domain=mma"
                + "&type_scope=single_event&start_datetime_max=" + maxParam + "&sort=start_datetime,id&limit=500",
            "/events/?state=upcoming&type=football_match&type=tennis_match&type=mma_match"
                + "&start_datetime_max=" + maxParam + "&sort=start_datetime,id&limit=500",
            "/events/?state=upcoming&type_domain=football&type_scope=single_event&limit=500"
        };
        List<JsonNode> pagesEvents = new ArrayList<>();
        Set<String> eventIds = new LinkedHashSet<>();
        for (String essai : essais) {
            String url = API + essai;
            int pages = 0;
            while (url != null && pages < 5 && eventIds.size() < MAX_EVENTS) {
                JsonNode page = get(url);
                if (page == null) break;
                pagesEvents.add(page);
                for (JsonNode e : page.path("events")) {
                    if (eventIds.size() < MAX_EVENTS) eventIds.add(e.path("id").asText());
                }
                String next = page.path("pagination").path("next_page").asText("");
                url = next.isEmpty() ? null : (next.startsWith("http") ? next : API + "/events/" + next);
                pages++;
            }
            if (!eventIds.isEmpty()) break;
        }
        ecrire(data.resolve("smarkets-events.json"), pagesEvents);

        // 2) Marches de ces evenements (20 evenements par appel).
        // Pas de parametre "limit" : Smarkets repond 400 a limit=500 ou 1000, et sans limit il renvoie tout.
        List<JsonNode> pagesMarkets = new ArrayList<>();
        Set<String> marketIds = new LinkedHashSet<>();
        for (List<String> lot : lots(new ArrayList<>(eventIds), 20)) {
            JsonNode page = get(API + "/events/" + String.join(",", lot) + "/markets/");
            if (page == null) continue;
            pagesMarkets.add(page);
            for (JsonNode m : page.path("markets")) marketIds.add(m.path("id").asText());
        }
        ecrire(data.resolve("smarkets-markets.json"), pagesMarkets);

        // 3) Issues (contracts) et 4) prix (quotes), 100 marches par appel.
        List<JsonNode> pagesContracts = new ArrayList<>();
        List<JsonNode> pagesQuotes = new ArrayList<>();
        for (List<String> lot : lots(new ArrayList<>(marketIds), 100)) {
            String ids = String.join(",", lot);
            JsonNode c = get(API + "/markets/" + ids + "/contracts/");
            if (c != null) pagesContracts.add(c);
            JsonNode q = get(API + "/markets/" + ids + "/quotes/");
            if (q != null) pagesQuotes.add(q);
        }
        ecrire(data.resolve("smarkets-contracts.json"), pagesContracts);
        ecrire(data.resolve("smarkets-quotes.json"), pagesQuotes);

        String status = "{\"run_at_utc\": " + BoostBot.q(Instant.now().toString())
                + ", \"events\": " + eventIds.size() + ", \"markets\": " + marketIds.size()
                + ", \"contracts_pages\": " + pagesContracts.size() + ", \"quotes_pages\": " + pagesQuotes.size()
                + ", \"log\": " + BoostBot.q(LOG.toString()) + "}\n";
        Files.writeString(data.resolve("smarkets-status.json"), status, StandardCharsets.UTF_8);
        System.out.println(status);
    }

    /** GET poli : une pause entre chaque appel, une seule nouvelle tentative si le site demande d'attendre. */
    static JsonNode get(String url) {
        for (int essai = 0; essai < 2; essai++) {
            try {
                Thread.sleep(300);
                HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                        .timeout(Duration.ofSeconds(30))
                        .header("Accept", "application/json")
                        .header("User-Agent", BoostBot.USER_AGENT)
                        .GET().build();
                HttpResponse<String> rep = HTTP.send(req, HttpResponse.BodyHandlers.ofString());
                if (rep.statusCode() == 429 && essai == 0) { Thread.sleep(5_000); continue; }
                if (rep.statusCode() != 200) {
                    LOG.append(rep.statusCode()).append(' ').append(couper(url)).append(" | ");
                    return null;
                }
                return JSON.readTree(rep.body());
            } catch (Exception e) {
                LOG.append(e.getClass().getSimpleName()).append(' ').append(couper(url)).append(" | ");
                return null;
            }
        }
        return null;
    }

    static void ecrire(Path fichier, List<JsonNode> pages) throws Exception {
        Files.writeString(fichier, JSON.writeValueAsString(pages), StandardCharsets.UTF_8);
    }

    static List<List<String>> lots(List<String> ids, int taille) {
        List<List<String>> res = new ArrayList<>();
        for (int i = 0; i < ids.size(); i += taille) res.add(ids.subList(i, Math.min(ids.size(), i + taille)));
        return res;
    }

    static String couper(String url) {
        return url.length() > 140 ? url.substring(0, 140) + "..." : url;
    }
}

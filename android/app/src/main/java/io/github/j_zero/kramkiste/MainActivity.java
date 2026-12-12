package io.github.j_zero.kramkiste;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.text.InputType;
import android.util.Base64;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.inputmethod.EditorInfo;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.SslErrorHandler;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import com.google.mlkit.vision.barcode.common.Barcode;
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions;
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import javax.net.ssl.SSLException;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;

/**
 * Thin shell around the Kramkiste web app: remembers the server address, lets the page use the
 * camera (code scanning), starts the phone camera for photos and opens label PDFs in a PDF viewer.
 * Everything else is the web app itself, so updating the server updates the app.
 */
public class MainActivity extends Activity {
    private static final String PREFS = "kramkiste";
    private static final String KEY_INSTANCES = "instances";   // JSON: [{name,url,id}]
    private static final String KEY_CURRENT = "current";         // instance ID last used
    private static final int REQ_FILE = 1;
    private static final int PERM_FILE_CAMERA = 2;
    private static final int PERM_WEB_CAMERA = 3;

    // Gruvbox Dark, same as the web app
    private static final int BG = 0xFF282828;
    private static final int CARD = 0xFF3C3836;
    private static final int TEXT = 0xFFEBDBB2;
    private static final int MUTED = 0xFFA89984;
    private static final int ACCENT = 0xFFFABD2F;
    private static final int RED = 0xFFFB4934;

    /** Forms that open in a new tab (label PDFs) are fetched here; a WebView cannot show PDFs. */
    private static final String FORMS_JS = """
            (function () {
              if (window.__kkForms) return;
              window.__kkForms = true;
              document.addEventListener('submit', function (e) {
                var f = e.target;
                if (!f || f.target !== '_blank') return;
                e.preventDefault();
                var post = (f.method || 'get').toLowerCase() === 'post';
                fetch(f.action, { method: post ? 'POST' : 'GET', body: post ? new FormData(f) : undefined,
                                  credentials: 'same-origin' })
                  .then(function (r) {
                    var type = r.headers.get('content-type') || '';
                    if (type.indexOf('application/pdf') !== 0) { window.location.href = r.url; return; }
                    return r.blob().then(function (b) {
                      var rd = new FileReader();
                      rd.onload = function () {
                        KramkisteApp.saveAndOpen(String(rd.result).split(',')[1], type, 'labels.pdf');
                      };
                      rd.readAsDataURL(b);
                    });
                  })
                  .catch(function () { window.location.reload(); });
              }, true);
            })();
            """;

    private FrameLayout root;
    private WebView web;
    private String serverUrl;
    private String serverId = "";
    private String serverHost;

    private ValueCallback<Uri[]> fileCallback;
    private WebChromeClient.FileChooserParams pendingChooser;
    private Uri cameraUri;
    private PermissionRequest pendingWebPermission;
    /** From a kramkiste://ID/CODE link: the instance and code to open. */
    private String pendingCode;
    private String pendingId;

    // ------------------------------------------------------------------ lifecycle

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        setContentView(root);

        // Edge-to-edge is enforced on current Android versions: keep content clear of the system bars
        // and above the keyboard.
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int l, t, r, b;
            if (Build.VERSION.SDK_INT >= 30) {
                Insets in = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
                l = in.left; t = in.top; r = in.right; b = in.bottom;
            } else {
                l = insets.getSystemWindowInsetLeft();
                t = insets.getSystemWindowInsetTop();
                r = insets.getSystemWindowInsetRight();
                b = insets.getSystemWindowInsetBottom();
            }
            v.setPadding(l, t, r, b);
            return insets;
        });

        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::handleBack);
        }

        handleLink(getIntent());
    }

    /** Opens the instance a kramkiste://ID/CODE link belongs to; unknown IDs lead to the add screen. */
    private void handleLink(Intent intent) {
        handleLink(intent, false);
    }

    private void handleLink(Intent intent, boolean refreshed) {
        pendingId = null;
        pendingCode = null;
        String[] link = parseLink(intent);
        if (link != null) {
            pendingId = link[0];
            pendingCode = link[1];
        }
        List<Instance> all = instances();
        Instance target = null;
        if (pendingId != null && !pendingId.isEmpty()) {
            target = find(all, pendingId);
            if (target == null && !refreshed && !all.isEmpty()) {
                // The server may have a new ID (reset, restored backup): ask the saved servers once.
                new Thread(() -> {
                    refreshInstanceIds();
                    runOnUiThread(() -> handleLink(intent, true));
                }).start();
                return;
            }
            if (target == null) {
                showSetup(pendingId, null, getString(R.string.unknown_instance, pendingId));
                return;
            }
        } else if (!all.isEmpty()) {
            target = find(all, prefs().getString(KEY_CURRENT, ""));
            if (target == null) {
                target = all.get(0);
            }
        }
        if (target == null) {
            showSetup(null, null, null);
        } else if (all.size() == 1 || pendingCode != null || !prefs().getString(KEY_CURRENT, "").isEmpty()) {
            open(target);
        } else {
            showInstances();
        }
    }

    // ------------------------------------------------------------------ instances

    private static class Instance {
        final String name, url, id, aliases;      // aliases: IDs of old systems the server has taken over, comma separated
        Instance(String name, String url, String id) { this(name, url, id, ""); }
        Instance(String name, String url, String id, String aliases) { this.name = name; this.url = url; this.id = id; this.aliases = aliases == null ? "" : aliases; }
        boolean answersTo(String wanted) {
            if (id.equalsIgnoreCase(wanted)) {
                return true;
            }
            for (String a : aliases.split(",")) {
                if (!a.isEmpty() && a.equalsIgnoreCase(wanted)) {
                    return true;
                }
            }
            return false;
        }
    }

    private List<Instance> instances() {
        List<Instance> out = new ArrayList<>();
        try {
            JSONArray arr = new JSONArray(prefs().getString(KEY_INSTANCES, "[]"));
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.getJSONObject(i);
                out.add(new Instance(o.getString("name"), o.getString("url"), o.getString("id"), o.optString("aliases", "")));
            }
        } catch (JSONException ignored) {
            // unreadable list: start empty
        }
        return out;
    }

    private void saveInstances(List<Instance> list) {
        JSONArray arr = new JSONArray();
        try {
            for (Instance i : list) {
                arr.put(new JSONObject().put("name", i.name).put("url", i.url).put("id", i.id).put("aliases", i.aliases));
            }
        } catch (JSONException ignored) {
            return;
        }
        prefs().edit().putString(KEY_INSTANCES, arr.toString()).apply();
    }

    private static Instance find(List<Instance> list, String id) {
        for (Instance i : list) {
            if (i.id.equalsIgnoreCase(id)) {
                return i;
            }
        }
        for (Instance i : list) {           // an old system that moved to this server
            if (id != null && !id.isEmpty() && i.answersTo(id)) {
                return i;
            }
        }
        return null;
    }

    /** Reads the current ID from every saved server and stores it when it changed. Runs off the UI thread. */
    private void refreshInstanceIds() {
        List<Instance> all = instances();
        List<Instance> updated = new ArrayList<>();
        boolean changed = false;
        String current = prefs().getString(KEY_CURRENT, "");
        for (Instance i : all) {
            String[] info = fetchInstanceInfo(i.url);
            String fresh = info == null ? null : info[0];
            if (fresh != null && fresh.equals(i.id) && !info[1].equals(i.aliases)) {
                updated.add(new Instance(i.name, i.url, i.id, info[1]));
                changed = true;
            } else if (fresh != null && !fresh.isEmpty() && !fresh.equals(i.id)) {
                if (i.id.equals(current)) {
                    prefs().edit().putString(KEY_CURRENT, fresh).apply();
                }
                if (i.id.equals(serverId)) {
                    serverId = fresh;
                }
                updated.add(new Instance(i.name, i.url, fresh, info[1]));
                changed = true;
            } else {
                updated.add(i);
            }
        }
        if (changed) {
            saveInstances(updated);
        }
    }

    private void open(Instance i) {
        new Thread(this::refreshInstanceIds).start();
        prefs().edit().putString(KEY_CURRENT, i.id).apply();
        serverId = i.id;
        showWeb(i.url);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleLink(intent);
    }

    /** kramkiste://ID/CODE -> {ID, CODE}; kramkiste://CODE (no ID) -> {"", CODE}; otherwise null. */
    private static String[] parseLink(Intent intent) {
        Uri data = intent == null ? null : intent.getData();
        if (data == null || !"kramkiste".equalsIgnoreCase(data.getScheme())) {
            return null;
        }
        String rest = Uri.decode(data.toString().substring("kramkiste://".length())).trim();
        while (rest.startsWith("/")) {
            rest = rest.substring(1);
        }
        while (rest.endsWith("/")) {
            rest = rest.substring(0, rest.length() - 1);
        }
        if (rest.isEmpty()) {
            return null;
        }
        int slash = rest.indexOf('/');
        return slash < 0 ? new String[]{"", rest} : new String[]{rest.substring(0, slash), rest.substring(slash + 1)};
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (Build.VERSION.SDK_INT < 33) {
            handleBack();
        } else {
            super.onBackPressed();
        }
    }

    private void handleBack() {
        if (web != null && web.getParent() != null && web.canGoBack()) {
            web.goBack();
        } else {
            finish();
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (web != null) {
            web.onPause();
        }
        CookieManager.getInstance().flush();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) {
            web.onResume();
        }
    }

    @Override
    protected void onDestroy() {
        destroyWeb();
        super.onDestroy();
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    private int dp(int value) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value,
                getResources().getDisplayMetrics()));
    }

    // ----------------------------------------------------------------- native screens

    private static String normalizeUrl(String input) {
        String s = input == null ? "" : input.trim();
        if (s.isEmpty()) {
            return null;
        }
        if (!s.matches("(?i)^https?://.*")) {
            s = "https://" + s;
        }
        Uri uri = Uri.parse(s);
        if (uri.getHost() == null || uri.getHost().isEmpty()) {
            return null;
        }
        while (s.endsWith("/")) {
            s = s.substring(0, s.length() - 1);
        }
        return s;
    }

    private Button button(String label, boolean primary) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextColor(primary ? BG : TEXT);
        b.setBackgroundColor(primary ? ACCENT : CARD);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(12);
        b.setLayoutParams(lp);
        return b;
    }

    private TextView text(String value, int sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(value);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        t.setGravity(Gravity.CENTER_HORIZONTAL);
        if (bold) {
            t.setTypeface(t.getTypeface(), android.graphics.Typeface.BOLD);
        }
        return t;
    }

    private LinearLayout column() {
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setGravity(Gravity.CENTER_VERTICAL);
        col.setPadding(dp(28), dp(28), dp(28), dp(28));
        ImageView logo = new ImageView(this);
        logo.setImageResource(R.mipmap.ic_launcher_foreground);
        col.addView(logo, new LinearLayout.LayoutParams(dp(150), dp(150)));
        ((LinearLayout.LayoutParams) logo.getLayoutParams()).gravity = Gravity.CENTER_HORIZONTAL;
        return col;
    }

    private void setScreen(LinearLayout col) {
        destroyWeb();
        root.removeAllViews();
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(col, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(scroll, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private EditText field(LinearLayout col, String hint, String value, boolean uri, boolean caps) {
        EditText input = new EditText(this);
        int type = InputType.TYPE_CLASS_TEXT | (uri ? InputType.TYPE_TEXT_VARIATION_URI : 0)
                | (caps ? InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS : 0);
        input.setInputType(type);
        input.setSingleLine(true);
        input.setHint(hint);
        input.setHintTextColor(MUTED);
        input.setTextColor(TEXT);
        input.setText(value == null ? "" : value);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(8);
        col.addView(input, lp);
        return input;
    }

    /** Add an instance: a name, the server address and the instance ID printed in its QR codes. */
    private void showSetup(String id, String url, String error) {
        LinearLayout col = column();
        col.addView(text(getString(R.string.setup_title), 20, TEXT, true));
        EditText name = field(col, getString(R.string.setup_name), "", false, false);
        EditText address = field(col, getString(R.string.setup_hint) + "  https://kramkiste.example.org", url, true, false);
        EditText ident = field(col, getString(R.string.setup_id), id, false, true);
        address.setImeOptions(EditorInfo.IME_ACTION_GO);
        TextView message = text(error == null ? "" : error, 14, RED, false);
        col.addView(message);
        col.addView(text(getString(R.string.setup_id_help), 12, MUTED, false));

        Button connect = button(getString(R.string.setup_connect), true);
        col.addView(connect);
        if (!instances().isEmpty()) {
            Button back = button(getString(R.string.back), false);
            back.setOnClickListener(v -> showInstances());
            col.addView(back);
        }

        Runnable submit = () -> {
            String normalized = normalizeUrl(address.getText().toString());
            String typed = ident.getText().toString().trim().toUpperCase();
            if (normalized == null || (!typed.isEmpty() && !typed.matches("[A-Z0-9]{3,12}"))) {
                message.setText(R.string.setup_invalid);
                return;
            }
            connect.setEnabled(false);
            message.setTextColor(MUTED);
            message.setText(R.string.setup_checking);
            // The server tells its own ID (/instance.json); a typed ID is the fallback.
            new Thread(() -> {
                String found = fetchInstanceId(normalized);
                runOnUiThread(() -> {
                    connect.setEnabled(true);
                    message.setTextColor(RED);
                    String ids = found != null ? found : typed;
                    if (found == null && certProblem) {
                        message.setText(R.string.cert_untrusted);    // https with a CA the phone does not know
                        return;
                    }
                    if (ids.isEmpty()) {
                        message.setText(R.string.setup_not_found);
                        return;
                    }
                    String label = name.getText().toString().trim();
                    // the same instance under another address (http → https) replaces every older entry
                    List<Instance> all = instances();
                    all.removeIf(i -> i.id.equalsIgnoreCase(ids));
                    Instance added = new Instance(label.isEmpty() ? Uri.parse(normalized).getHost() : label, normalized, ids);
                    all.add(added);
                    saveInstances(all);
                    open(added);
                });
            }).start();
        };
        connect.setOnClickListener(v -> submit.run());
        address.setOnEditorActionListener((v, action, event) -> {
            submit.run();
            return true;
        });
        setScreen(col);
    }

    /** Reads {"app":"kramkiste","id":"..."} from the server; null if it is not a reachable Kramkiste. */
    private static String fetchInstanceId(String baseUrl) {
        String[] info = fetchInstanceInfo(baseUrl);
        return info == null ? null : info[0];
    }

    /** Set by the last fetchInstanceInfo: the server has https, but its certificate is not trusted. */
    private static volatile boolean certProblem = false;

    /** {id, aliases as "A,B"} of a server; null if it is not a reachable Kramkiste. */
    private static String[] fetchInstanceInfo(String baseUrl) {
        HttpURLConnection conn = null;
        certProblem = false;
        try {
            conn = (HttpURLConnection) new URL(baseUrl + "/instance.json").openConnection();
            conn.setConnectTimeout(6000);
            conn.setReadTimeout(6000);
            conn.setInstanceFollowRedirects(true);
            if (conn.getResponseCode() != 200) {
                return null;
            }
            try (InputStream in = conn.getInputStream()) {
                java.io.ByteArrayOutputStream bytes = new java.io.ByteArrayOutputStream();
                byte[] chunk = new byte[1024];
                int n;
                while ((n = in.read(chunk)) > 0 && bytes.size() < 4096) {
                    bytes.write(chunk, 0, n);
                }
                JSONObject o = new JSONObject(bytes.toString("UTF-8"));
                String id = o.optString("id", "").trim().toUpperCase();
                StringBuilder aliases = new StringBuilder();
                JSONArray list = o.optJSONArray("aliases");
                for (int k = 0; list != null && k < list.length(); k++) {
                    String a = list.optString(k, "").trim().toUpperCase();
                    if (a.matches("[A-Z0-9]{3,12}")) {
                        aliases.append(aliases.length() > 0 ? "," : "").append(a);
                    }
                }
                return "kramkiste".equals(o.optString("app")) && id.matches("[A-Z0-9]{3,12}") ? new String[]{id, aliases.toString()} : null;
            }
        } catch (SSLException e) {
            certProblem = true;
            return null;
        } catch (Exception e) {
            return null;
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private void showInstances() {
        LinearLayout col = column();
        col.addView(text(getString(R.string.instances_title), 20, TEXT, true));
        for (Instance i : instances()) {
            LinearLayout line = new LinearLayout(this);
            line.setOrientation(LinearLayout.HORIZONTAL);
            Button b = button(i.name + "\n" + i.id, i.id.equalsIgnoreCase(prefs().getString(KEY_CURRENT, "")));
            b.setOnClickListener(v -> open(i));
            line.addView(b, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
            Button del = button("\u2715", false);
            del.setContentDescription(getString(R.string.instance_remove));
            del.setOnClickListener(v -> new android.app.AlertDialog.Builder(this)
                    .setMessage(getString(R.string.instance_remove_confirm, i.name))
                    .setPositiveButton(R.string.instance_remove, (d, w) -> {
                        List<Instance> all = instances();
                        all.removeIf(x -> x.id.equalsIgnoreCase(i.id) && x.url.equals(i.url));   // exactly this entry
                        saveInstances(all);
                        if (prefs().getString(KEY_CURRENT, "").equalsIgnoreCase(i.id)) {
                            prefs().edit().remove(KEY_CURRENT).apply();
                        }
                        Toast.makeText(this, getString(R.string.instance_removed, i.name), Toast.LENGTH_SHORT).show();
                        if (all.isEmpty()) {
                            showSetup(null, null, null);
                        } else {
                            showInstances();
                        }
                    })
                    .setNegativeButton(android.R.string.cancel, null)
                    .show());
            LinearLayout.LayoutParams small = new LinearLayout.LayoutParams(dp(56), LinearLayout.LayoutParams.MATCH_PARENT);
            small.topMargin = dp(12);
            small.leftMargin = dp(8);
            line.addView(del, small);       // a narrow button: the name keeps the width
            col.addView(line);
        }
        col.addView(text(getString(R.string.instances_help), 12, MUTED, false));
        Button add = button(getString(R.string.instance_add), false);
        add.setOnClickListener(v -> showSetup(null, null, null));
        col.addView(add);
        setScreen(col);
    }

    private void showError() {
        showError(false);
    }

    /** cert: the server answered with a certificate the phone does not trust (own CA not installed). */
    private void showError(boolean cert) {
        LinearLayout col = column();
        col.addView(text(getString(cert ? R.string.cert_title : R.string.error_title), 20, TEXT, true));
        col.addView(text(serverUrl, 14, MUTED, false));
        if (cert) {
            col.addView(text(getString(R.string.cert_help), 14, TEXT, false));
        }
        Button retry = button(getString(R.string.error_retry), true);
        retry.setOnClickListener(v -> showWeb(serverUrl));
        col.addView(retry);
        Button change = button(getString(R.string.error_change), false);
        change.setOnClickListener(v -> showInstances());
        col.addView(change);
        setScreen(col);
    }

    // ---------------------------------------------------------------------- WebView

    private void destroyWeb() {
        if (web != null) {
            root.removeView(web);
            web.destroy();
            web = null;
        }
    }

    private void showWeb(String url) {
        destroyWeb();
        root.removeAllViews();
        serverUrl = url;
        serverHost = Uri.parse(url).getHost();

        web = new WebView(this);
        web.setBackgroundColor(BG);
        WebSettings st = web.getSettings();
        st.setJavaScriptEnabled(true);
        st.setDomStorageEnabled(true);
        st.setMediaPlaybackRequiresUserGesture(false);
        st.setAllowFileAccess(false);
        st.setAllowContentAccess(false);
        st.setUserAgentString(st.getUserAgentString() + " KramkisteApp/1");

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(web, false);

        web.setWebViewClient(new Client());
        web.setWebChromeClient(new Chrome());
        web.addJavascriptInterface(new Bridge(), "KramkisteApp");
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        if (pendingCode != null) {
            web.loadUrl(url + "/c/" + Uri.encode(pendingCode));
            pendingCode = null;
            pendingId = null;
        } else {
            web.loadUrl(url);
        }
    }

    private boolean sameServer(Uri uri) {
        String scheme = uri.getScheme();
        return scheme != null && (scheme.equals("http") || scheme.equals("https"))
                && serverHost != null && serverHost.equalsIgnoreCase(uri.getHost());
    }

    private void openExternal(Uri uri) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, uri));
        } catch (ActivityNotFoundException ignored) {
            // nothing can open it, so there is nothing to do
        }
    }

    private class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            if (sameServer(request.getUrl())) {
                return false;
            }
            // Sign-in by a proxy (Cloudflare Access, Authelia …): the server redirects to the sign-in page of another
            // host, and that page leads back. Both stay in the app, or the sign-in cookie would end up in the browser.
            // Only links tapped on a page of the server itself (datasheets, shops) open outside.
            String scheme = request.getUrl().getScheme();
            boolean web = "http".equals(scheme) || "https".equals(scheme);
            String current = view.getUrl();
            if (web && (request.isRedirect() || (current != null && !sameServer(Uri.parse(current))))) {
                return false;
            }
            openExternal(request.getUrl());
            return true;
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) {
                showError(error.getErrorCode() == ERROR_FAILED_SSL_HANDSHAKE);
            }
        }

        @Override
        public void onReceivedSslError(WebView view, SslErrorHandler handler, android.net.http.SslError error) {
            handler.cancel();                              // never load a page with a bad certificate
            if (sameServer(Uri.parse(error.getUrl()))) {
                showError(true);
            }
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            view.evaluateJavascript(FORMS_JS, null);
            CookieManager.getInstance().flush();
        }
    }

    private class Chrome extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            finishFileChooser(null);
            fileCallback = callback;
            pendingChooser = params;
            if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                launchChooser(true);
            } else {
                requestPermissions(new String[]{Manifest.permission.CAMERA}, PERM_FILE_CAMERA);
            }
            return true;
        }

        /** getUserMedia from the scan page: only video, only for our own server. */
        @Override
        public void onPermissionRequest(PermissionRequest request) {
            boolean video = false;
            for (String r : request.getResources()) {
                if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(r)) {
                    video = true;
                }
            }
            if (!video || !sameServer(request.getOrigin())) {
                request.deny();
                return;
            }
            if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                request.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
            } else {
                pendingWebPermission = request;
                requestPermissions(new String[]{Manifest.permission.CAMERA}, PERM_WEB_CAMERA);
            }
        }
    }

    // ------------------------------------------------------------ photos and files

    private Uri newPhotoUri() {
        ContentValues v = new ContentValues();
        v.put(MediaStore.Images.Media.DISPLAY_NAME, "kramkiste_" + System.currentTimeMillis() + ".jpg");
        v.put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg");
        v.put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/Kramkiste");
        try {
            return getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, v);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private void launchChooser(boolean allowCamera) {
        WebChromeClient.FileChooserParams p = pendingChooser;
        String type = "*/*";
        if (p != null && p.getAcceptTypes() != null) {
            for (String a : p.getAcceptTypes()) {
                if (a != null && !a.isEmpty()) {
                    type = a;
                    break;
                }
            }
        }
        Intent pick = new Intent(Intent.ACTION_GET_CONTENT);
        pick.addCategory(Intent.CATEGORY_OPENABLE);
        pick.setType(type);
        if (p != null && p.getMode() == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE) {
            pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        }

        Intent camera = null;
        cameraUri = null;
        if (allowCamera && type.startsWith("image/")) {
            cameraUri = newPhotoUri();
            if (cameraUri != null) {
                camera = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
                camera.putExtra(MediaStore.EXTRA_OUTPUT, cameraUri);
            }
        }

        Intent chosen;
        if (camera != null && p != null && p.isCaptureEnabled()) {
            chosen = camera;
        } else {
            chosen = Intent.createChooser(pick, null);
            if (camera != null) {
                chosen.putExtra(Intent.EXTRA_INITIAL_INTENTS, new Intent[]{camera});
            }
        }
        try {
            startActivityForResult(chosen, REQ_FILE);
        } catch (ActivityNotFoundException | SecurityException e) {
            discardCameraUri();
            finishFileChooser(null);
        }
    }

    private void discardCameraUri() {
        if (cameraUri != null) {
            try {
                getContentResolver().delete(cameraUri, null, null);
            } catch (RuntimeException ignored) {
                // an empty placeholder in the gallery is harmless
            }
            cameraUri = null;
        }
    }

    private void finishFileChooser(Uri[] result) {
        if (fileCallback != null) {
            fileCallback.onReceiveValue(result);
            fileCallback = null;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode != REQ_FILE) {
            super.onActivityResult(requestCode, resultCode, data);
            return;
        }
        Uri[] result = null;
        if (resultCode == RESULT_OK) {
            if (data != null && data.getClipData() != null) {
                int n = data.getClipData().getItemCount();
                result = new Uri[n];
                for (int i = 0; i < n; i++) {
                    result[i] = data.getClipData().getItemAt(i).getUri();
                }
            } else if (data != null && data.getData() != null) {
                result = new Uri[]{data.getData()};
            } else if (cameraUri != null) {
                result = new Uri[]{cameraUri};
            }
        }
        // Keep the camera placeholder only if the photo was really taken with it.
        boolean usedCamera = result != null && cameraUri != null && result.length == 1
                && cameraUri.equals(result[0]);
        if (!usedCamera) {
            discardCameraUri();
        }
        cameraUri = null;
        finishFileChooser(result);
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        boolean granted = results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED;
        if (code == PERM_FILE_CAMERA) {
            launchChooser(granted);
        } else if (code == PERM_WEB_CAMERA && pendingWebPermission != null) {
            if (granted) {
                pendingWebPermission.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
            } else {
                pendingWebPermission.deny();
            }
            pendingWebPermission = null;
        } else {
            super.onRequestPermissionsResult(code, permissions, results);
        }
    }

    // ------------------------------------------------------------------- JS bridge

    /** Called by the web page; only pages of the configured server are ever loaded in this view. */
    private class Bridge {
        @JavascriptInterface
        public void saveAndOpen(String base64, String mime, String name) {
            runOnUiThread(() -> savePdfAndOpen(base64, mime));
        }

        @JavascriptInterface
        public void scan() {
            runOnUiThread(() -> startScan());
        }

        /** Scan for a form field (label of a place, code of a new item): the text goes back to the page as
         *  window.kramkisteCode(text), null when cancelled; nothing is opened. */
        @JavascriptInterface
        public void scanCode() {
            runOnUiThread(() -> startCodeScan());
        }

        @JavascriptInterface
        public void changeServer() {
            runOnUiThread(() -> showInstances());
        }
    }

    /** Native scan screen (works on plain http, where the WebView has no camera access). */
    private void startScan() {
        GmsBarcodeScannerOptions options = new GmsBarcodeScannerOptions.Builder()
                .setBarcodeFormats(Barcode.FORMAT_ALL_FORMATS).enableAutoZoom().build();
        GmsBarcodeScanning.getClient(this, options).startScan()
                .addOnSuccessListener(barcode -> onScanned(barcode.getRawValue()))
                .addOnFailureListener(e -> callWeb("window.kramkisteScanFailed && window.kramkisteScanFailed()"));
    }

    private void startCodeScan() {
        GmsBarcodeScannerOptions options = new GmsBarcodeScannerOptions.Builder()
                .setBarcodeFormats(Barcode.FORMAT_ALL_FORMATS).enableAutoZoom().build();
        String back = "window.kramkisteCode && window.kramkisteCode(%s)";
        GmsBarcodeScanning.getClient(this, options).startScan()
                .addOnSuccessListener(barcode -> callWeb(String.format(back, JSONObject.quote(
                        barcode.getRawValue() == null ? "" : barcode.getRawValue()))))
                .addOnCanceledListener(() -> callWeb(String.format(back, "null")))
                .addOnFailureListener(e -> callWeb(String.format(back, "\"\"")));
    }

    private void onScanned(String text) {
        if (text == null || text.isEmpty()) {
            return;
        }
        Intent link = new Intent(Intent.ACTION_VIEW, Uri.parse(text));
        String[] parsed = parseLink(link);
        if (parsed != null && !parsed[0].isEmpty()) {
            handleLink(link);      // may switch to another instance
        } else {
            callWeb("window.kramkisteScanned && window.kramkisteScanned(" + JSONObject.quote(text) + ")");
        }
    }

    private void callWeb(String js) {
        if (web != null) {
            web.evaluateJavascript(js, null);
        }
    }

    private void savePdfAndOpen(String base64, String mime) {
        if (mime == null || !mime.startsWith("application/pdf")) {
            return;
        }
        ContentResolver resolver = getContentResolver();
        try {
            byte[] data = Base64.decode(base64, Base64.DEFAULT);
            ContentValues v = new ContentValues();
            v.put(MediaStore.Downloads.DISPLAY_NAME, "kramkiste-labels-" + System.currentTimeMillis() + ".pdf");
            v.put(MediaStore.Downloads.MIME_TYPE, "application/pdf");
            v.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
            v.put(MediaStore.Downloads.IS_PENDING, 1);
            Uri uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
            if (uri == null) {
                throw new IllegalStateException("insert failed");
            }
            try (OutputStream os = resolver.openOutputStream(uri)) {
                os.write(data);
            }
            v.clear();
            v.put(MediaStore.Downloads.IS_PENDING, 0);
            resolver.update(uri, v, null, null);

            Intent view = new Intent(Intent.ACTION_VIEW);
            view.setDataAndType(uri, "application/pdf");
            view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            try {
                startActivity(view);
            } catch (ActivityNotFoundException e) {
                Toast.makeText(this, R.string.no_pdf_viewer, Toast.LENGTH_LONG).show();
            }
        } catch (Exception e) {
            Toast.makeText(this, R.string.save_failed, Toast.LENGTH_LONG).show();
        }
    }
}

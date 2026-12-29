package android.webkit;
import android.content.Context;
import android.view.View;
public class WebView extends View {
    public WebView(Context ctx) { super(ctx); }
    public WebSettings getSettings(){ return new WebSettings(); }
    public void clearCache(boolean includeDiskFiles) {}
    public void clearHistory() {}
    public void setWebViewClient(WebViewClient client) {}
    public void setWebChromeClient(WebChromeClient client) {}
    public void addJavascriptInterface(Object obj, String name) {}
    public void loadUrl(String url) {}
    public void loadDataWithBaseURL(String baseUrl, String data, String mimeType,
                                    String encoding, String historyUrl) {}
    public void evaluateJavascript(String script, ValueCallback<String> callback) {}
    public void destroy() {}
}

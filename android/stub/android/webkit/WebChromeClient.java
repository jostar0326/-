package android.webkit;
import android.content.Intent;
import android.net.Uri;
public class WebChromeClient {
    public WebChromeClient() {}
    public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                     FileChooserParams params) { return false; }
    public static class FileChooserParams {
        public Intent createIntent(){ return new Intent(); }
        public static Uri[] parseResult(int resultCode, Intent intent){ return null; }
    }
}

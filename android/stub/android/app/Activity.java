package android.app;
import android.content.*; import android.net.Uri; import android.os.Bundle; import android.view.View;
import android.content.res.AssetManager; import android.content.res.Resources;
public class Activity extends Context {
    public static final int RESULT_OK = -1;
    protected void onCreate(Bundle b) {}
    protected void onActivityResult(int req, int res, Intent data) {}
    protected void onStop() {}
    protected void onStart() {}
    protected void onDestroy() {}
    public void setContentView(View v) {}
    public View findViewById(int id){ return null; }
    public void startActivityForResult(Intent i, int req) {}
    public void runOnUiThread(Runnable r) {}
    public void recreate() {}
    public Intent getIntent(){ return null; }
    public Resources getResources(){ return null; }
    public AssetManager getAssets(){ return null; }
    public SharedPreferences getSharedPreferences(String n, int m){ return null; }
    public java.io.File getCacheDir(){ return null; }
    public java.io.File getExternalCacheDir(){ return null; }
    public ContentResolver getContentResolver(){ return null; }
    public void setTitle(CharSequence s) {}
    public void onBackPressed() {}
}

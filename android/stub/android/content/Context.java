package android.content;
public class Context {
    public static final int MODE_PRIVATE = 0;
    public SharedPreferences getSharedPreferences(String n, int mode){ return null; }
    public android.content.res.AssetManager getAssets(){ return null; }
    public java.io.File getCacheDir(){ return null; }
    public java.io.File getExternalFilesDir(String type){ return null; }
    public java.io.File getFilesDir(){ return null; }
    public ContentResolver getContentResolver(){ return null; }
    public android.content.res.Resources getResources(){ return null; }
    public Context getApplicationContext(){ return this; }
}

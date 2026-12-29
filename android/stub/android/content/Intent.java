package android.content;
import android.net.Uri;
public class Intent {
    public static final String ACTION_OPEN_DOCUMENT = "android.intent.action.OPEN_DOCUMENT";
    public static final String ACTION_CREATE_DOCUMENT = "android.intent.action.CREATE_DOCUMENT";
    public static final String ACTION_GET_CONTENT = "android.intent.action.GET_CONTENT";
    public static final String EXTRA_ALLOW_MULTIPLE = "android.intent.extra.ALLOW_MULTIPLE";
    public static final String CATEGORY_OPENABLE = "android.intent.category.OPENABLE";
    public static final String EXTRA_TITLE = "android.intent.extra.TITLE";
    public Intent() {}
    public Intent(String action) {}
    public Intent setType(String t){ return this; }
    public Intent addCategory(String c){ return this; }
    public Intent putExtra(String k, String v){ return this; }
    public Intent putExtra(String k, boolean v){ return this; }
    public static Intent createChooser(Intent target, CharSequence title){ return target; }
    public Uri getData(){ return null; }
}

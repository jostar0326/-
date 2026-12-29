package android.view;
import android.content.Context; import android.view.View;
public class ViewGroup extends View implements ViewParent {
    public ViewGroup(Context c){ super(c); }
    public void addView(View v){}
    public void addView(View v, LayoutParams p){}
    public void removeAllViews(){}
    public void removeView(View v){}
    public int getChildCount(){ return 0; }
    public View getChildAt(int i){ return null; }
    public static class LayoutParams {
        public static final int MATCH_PARENT = -1, WRAP_CONTENT = -2;
        public LayoutParams(int w, int h){}
        public int width, height;
        public int topMargin, bottomMargin, leftMargin, rightMargin;
    }
}

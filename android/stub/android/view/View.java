package android.view;
import android.content.Context;
public class View {
    public static final int VISIBLE = 0, INVISIBLE = 4, GONE = 8;
    public View(Context c) {}
    public interface OnClickListener { void onClick(View v); }
    public void setOnClickListener(OnClickListener l){}
    public interface OnFocusChangeListener { void onFocusChange(View v, boolean hasFocus); }
    public void setOnFocusChangeListener(OnFocusChangeListener l){}
    public void setVisibility(int v){}
    public void setTag(Object o){}
    public Object getTag(){ return null; }
    public void setBackgroundColor(int c){}
    public void setBackground(android.graphics.drawable.Drawable d){}
    protected void onDraw(android.graphics.Canvas c){}
    public void invalidate(){}
    public int getWidth(){ return 0; }
    public int getHeight(){ return 0; }
    public boolean onTouchEvent(android.view.MotionEvent e){ return false; }
    public void setMinimumHeight(int h){}
    public void setMinimumWidth(int w){}
    public void setBackgroundDrawable(android.graphics.drawable.Drawable d){}
    public void setPadding(int l,int t,int r,int b){}
    public void setEnabled(boolean e){}
    public void setLayoutParams(ViewGroup.LayoutParams p){}
    public int getId(){ return 0; }
    public ViewParent getParent(){ return null; }
    public void setId(int id){}
}

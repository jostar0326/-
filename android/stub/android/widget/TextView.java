package android.widget;
import android.content.Context; import android.view.View;
public class TextView extends View {
    public TextView(Context c){ super(c); }
    public void setText(CharSequence s){}
    public void setTextSize(float s){}
    public void setTextColor(int c){}
    public void setTypeface(android.graphics.Typeface t){}
    public void setTypeface(android.graphics.Typeface t, int style){}
    public android.graphics.Typeface getTypeface(){ return null; }
    public void append(CharSequence s){}
    public void setMinLines(int n){}
    public void setMovementMethod(android.text.method.MovementMethod m){}
    public void setGravity(int g){}
    public void addTextChangedListener(android.text.TextWatcher w){}
}

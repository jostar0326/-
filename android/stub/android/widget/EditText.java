package android.widget;
import android.content.Context;
import android.text.Editable;
public class EditText extends TextView {
    public EditText(Context c){ super(c); }
    public Editable getText(){ return null; }
    public void setHint(CharSequence s){}
    public void setInputType(int t){}
}

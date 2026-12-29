package android.widget;
import android.content.Context; import android.view.View;
public class RadioGroup extends LinearLayout {
    public static final int VERTICAL = 1, HORIZONTAL = 0;
    public RadioGroup(Context c){ super(c); }
    public interface OnCheckedChangeListener { void onCheckedChanged(RadioGroup g, int id); }
    public void setOnCheckedChangeListener(OnCheckedChangeListener l){}
    public int getCheckedRadioButtonId(){ return -1; }
    public void check(int id){}
}

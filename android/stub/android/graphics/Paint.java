package android.graphics;
public class Paint {
    public static final int ANTI_ALIAS_FLAG = 1;
    public Paint(){}
    public Paint(int flags){}
    public void setAntiAlias(boolean b){}
    public void setColor(int c){}
    public void setAlpha(int a){}
    public void setStrokeWidth(float w){}
    public void setStyle(Style s){}
    public void setStrokeCap(Cap c){}
    public enum Style { FILL, STROKE, FILL_AND_STROKE }
    public enum Cap { BUTT, ROUND, SQUARE }
}

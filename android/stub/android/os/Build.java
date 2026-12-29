package android.os;
public class Build {
    public static class VERSION {
        // 非 final，避免 javac 把值内联进字节码；运行时读取真实系统值。
        public static int SDK_INT = 0;
    }
}

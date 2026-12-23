package top.xinmatrix.secretarylab;

import android.os.Bundle;
import android.widget.*;

public class Health extends LocalPage {
    private TextView summary;
    private EditText pin;
    private Button check;
    private final TextView[] rows = new TextView[Preflight.NAMES.length];

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column, "启动自检", 26);
        summary = label(column,"",16);
        LinearLayout box = card("电脑核验", "启动只验证加密连接。输入配对码可核对归档、唤醒和同步配置。不会开麦、读取私人正文或调用付费接口。");
        pin = pinField(box);
        check = button(box, "重新检查", v -> {
            if (pin.length()!=0 && pin.length()!=6) { pin.setError("需要六位配对码"); return; }
            String code = pin.length()==6 ? pin.getText().toString() : null;
            pin.setText("");
            run(code);
        });
        for (int i=0;i<rows.length;i++) {
            LinearLayout item = card((i<9?"0":"")+(i+1)+"   "+Preflight.NAMES[i],"");
            rows[i] = label(item,"",15);
            if (i==4) button(item,"管理权限",v -> open(Info.class));
            if (i==10) button(item,"同步记录",v -> open(Sync.class));
            if (i==12) button(item,"查看记忆",v -> open(Notes.class));
        }
    }
    @Override protected void onResume() { super.onResume(); run(null); }
    private int generation;
    private void run(String code) {
        int token=++generation;
        summary.setText("正在检查本机与电脑…");
        check.setEnabled(false);
        for (TextView view : rows) view.setText("检查中…");
        Preflight.run(this,code,result -> {
            if (token!=generation) return;
            summary.setText(result.summary);
            check.setEnabled(true);
            for (int i=0;i<rows.length;i++) rows[i].setText(result.lines[i]);
        });
    }
}

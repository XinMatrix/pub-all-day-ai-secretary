package top.xinmatrix.secretarylab;

import android.app.Activity;
import android.content.Intent;
import android.graphics.*;
import android.graphics.drawable.*;
import android.os.Bundle;
import android.view.*;
import android.widget.*;

abstract class LocalPage extends Activity {
    LinearLayout column;
    ScrollView scroll;
    static final String GREEN = "#12634F", INK = "#153B34";

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        getWindow().setStatusBarColor(Color.parseColor("#103E35"));
        getWindow().setNavigationBarColor(Color.parseColor("#103E35"));
        scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.setBackgroundColor(Color.parseColor("#F1F5F2"));
        column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(18), dp(14), dp(18), dp(42));
        scroll.addView(column);
        setContentView(scroll);
        if (!(this instanceof Main)) {
            TextView back = label(column, "‹   返回", 16);
            back.setMinHeight(dp(48));
            back.setGravity(Gravity.CENTER_VERTICAL);
            back.setOnClickListener(v -> finish());
        }
    }

    void open(Class<?> page) { startActivity(new Intent(this, page)); }
    int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    GradientDrawable surface(String color, int radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor(color));
        bg.setCornerRadius(dp(radius));
        return bg;
    }

    LinearLayout card(String title, String hint) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(16), dp(10), dp(16), dp(16));
        box.setBackground(surface("#FFFFFF",18));
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(12);
        column.addView(box, p);
        if (!title.isEmpty()) label(box, title, 19);
        if (!hint.isEmpty()) label(box, hint, 14);
        return box;
    }

    TextView label(LinearLayout parent, String text, int size) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setPadding(0, dp(5), 0, dp(5));
        view.setLineSpacing(dp(2), 1);
        view.setTextColor(Color.parseColor(size <= 14 ? "#48645D" : INK));
        if (size >= 18) view.setTypeface(Typeface.DEFAULT_BOLD);
        parent.addView(view, -1, -2);
        return view;
    }

    void tint(Button b, String color, String ink) {
        b.setTextColor(Color.parseColor(ink));
        b.setBackground(new RippleDrawable(android.content.res.ColorStateList.valueOf(0x22105342),
            surface(color, 12), null));
    }

    Button button(LinearLayout parent, String title, View.OnClickListener action) {
        Button b = new Button(this);
        b.setText(title);
        b.setAllCaps(false);
        b.setTextSize(15);
        tint(b, "#E7F2EC", GREEN);
        b.setMinHeight(dp(48));
        b.setPadding(dp(10), dp(8), dp(10), dp(8));
        b.setOnClickListener(action);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(7);
        parent.addView(b, p);
        return b;
    }

    EditText pinField(LinearLayout parent) {
        EditText input = new EditText(this);
        input.setHint("电脑上的六位配对码");
        input.setTextSize(16);
        input.setSaveEnabled(false);
        input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        input.setInputType(android.text.InputType.TYPE_CLASS_NUMBER |
            android.text.InputType.TYPE_NUMBER_VARIATION_PASSWORD);
        input.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(6)});
        parent.addView(input, -1, -2);
        return input;
    }
}

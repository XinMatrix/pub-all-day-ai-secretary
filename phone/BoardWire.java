package top.xinmatrix.secretarylab;

import java.io.*;
import java.util.Arrays;
import java.util.Base64;

/** Transport only. The PC and board hold the two one-use session keys. */
final class BoardWire {
    static final int SIZE=84, CAPTURE=310, WARMUP=110;
    interface Link {
        void start() throws Exception;
        void send(byte[] packet) throws Exception;
        byte[] next() throws Exception;
        void status(String text);
    }

    private static void require(boolean ok) throws IOException {
        if (!ok) throw new IOException("耳麦数据不完整或顺序异常，请重试。");
    }
    private static void check(byte[] p,int type,int seq) throws IOException {
        require(p.length==SIZE && p[0]==3 && p[1]==type &&
                (p[2]&255)==(seq&255) && (p[3]&255)==(seq>>>8));
    }
    private static byte[] part(byte[] batch,int index,int type,int seq) throws IOException {
        byte[] p=Arrays.copyOfRange(batch,index*SIZE,(index+1)*SIZE);
        check(p,type,seq);
        return p;
    }
    private static byte[] batch(String line,String kind,int limit) throws IOException {
        if (line==null) throw new IOException("电脑连接已中断。");
        if (line.equals("ERR QUIET")) throw new IOException("没听清问题，请靠近线麦再试。");
        if (line.equals("ERR ANSWER")) throw new IOException("未获得简短回答，请用马斯克开头提问。");
        if (line.equals("ERR BOARD")) throw new IOException("主板没有确认音频状态，请检查 USB 连接。");
        require(line.startsWith(kind+" ") && line.length()<=limit*112+6);
        byte[] b=Base64.getDecoder().decode(line.substring(kind.length()+1));
        require(b.length%SIZE==0 && b.length<=SIZE*limit);
        return b;
    }
    static void ask(Link link,BufferedReader from,OutputStream to) throws Exception {
        byte[] control=batch(from.readLine(),"CAP",15);
        require(control.length==SIZE*15);
        link.start();
        link.send(part(control,0,4,0));
        byte[] capture=new byte[CAPTURE*SIZE];
        try {
            for(int i=0;i<CAPTURE;i++) {
                byte[] p=link.next();
                check(p,1,i);
                System.arraycopy(p,0,capture,i*SIZE,SIZE);
                if(i%25==0) link.send(part(control,1+i/25,6,1+i/25));
                if(i>=WARMUP && (i-WARMUP)%50==0)
                    link.status("现在说话 · 还剩 "+((CAPTURE-i)/50)+" 秒");
            }
            link.send(part(control,14,7,14));
            link.status("提问已结束，正在等回答…");
            to.write(capture);
            to.flush();
        } finally {
            Arrays.fill(capture,(byte)0);
        }
        byte[] play=batch(from.readLine(),"PLAY",305);
        int count=play.length/SIZE-3;
        require(count>=1 && count<=302);
        link.status("耳机正在播放回答");
        link.start();
        link.send(part(play,0,4,0));
        for(int i=0;i<15+count+40;i++) {
            check(link.next(),1,i);
            if(i==0) link.send(part(play,1,6,1));
            if(i>=15 && i<15+count)
                link.send(part(play,i-15+2,2,i-15+2));
        }
        link.send(part(play,count+2,7,count+6));
        to.write('F');
        to.flush();
        require("DONE".equals(from.readLine()));
    }
}

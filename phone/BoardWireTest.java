package top.xinmatrix.secretarylab;

import java.io.*;
import java.util.*;

/** Runs without Android. A pipe fixture can additionally supply authenticated test packets. */
public final class BoardWireTest implements BoardWire.Link {
    final List<byte[]> sent=new ArrayList<>();
    byte[] frames;
    int index,starts,seconds;
    boolean swap;
    public void start(){index=0;starts++;}
    public void send(byte[] packet){sent.add(packet);}
    public byte[] next(){
        int i=index++;
        if(swap && i==6)i--;
        if(frames!=null && starts==1) return Arrays.copyOfRange(frames,i*84,(i+1)*84);
        return packet(1,i);
    }
    public void status(String msg){if(msg.startsWith("现在说话"))seconds++;}
    static byte[] packet(int type,int seq){
        byte[] p=new byte[84];
        p[0]=3;p[1]=(byte)type;p[2]=(byte)seq;p[3]=(byte)(seq>>8);
        return p;
    }
    static void require(boolean condition){if(!condition) throw new AssertionError();}
    static String part(int type,int seq){return Base64.getEncoder().encodeToString(packet(type,seq));}
    static String script(int count){
        StringBuilder s=new StringBuilder("CAP ").append(part(4,0));
        for(int i=1;i<=13;i++)s.append(part(6,i));
        s.append(part(7,14)).append("\nPLAY ").append(part(4,0)).append(part(6,1));
        for(int i=0;i<count;i++)s.append(part(2,i+2));
        return s.append(part(7,count+6)).append("\nDONE\n").toString();
    }
    public static void main(String[] args) throws Exception {
        if(args.length==1 && args[0].equals("pipe")){
            BoardWireTest t=new BoardWireTest();
            BufferedReader from=new BufferedReader(new InputStreamReader(System.in,"US-ASCII"));
            t.frames=Base64.getDecoder().decode(from.readLine());
            BoardWire.ask(t,from,System.out);
            for(byte[] p:t.sent) System.out.write(p);
            System.out.flush();
            return;
        }
        for(int count:new int[]{1,65,302,303}){
            for(boolean swap:new boolean[]{false,true}){
                BoardWireTest t=new BoardWireTest();
                t.swap=swap;
                ByteArrayOutputStream out=new ByteArrayOutputStream();
                try {
                    BoardWire.ask(t,new BufferedReader(new StringReader(script(count))),out);
                    require(!swap && count<=302 && t.seconds==4 && t.starts==2);
                    require(t.sent.size()==15+count+3 && out.size()==310*84+1);
                } catch(IOException bad){
                    require(swap || count>302);
                    if(swap)require(out.size()==0);
                }
            }
        }
        System.out.println("BoardWire: 8 timing, bounds and ordering cases passed");
    }
}

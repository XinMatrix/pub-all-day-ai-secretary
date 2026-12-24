package top.xinmatrix.secretarylab;

import java.io.*;
import java.net.URL;
import java.nio.file.*;
import java.util.*;

/** JVM half of the Python interop test. Never packaged into the app. */
public final class ObsTransferTest {
    public static void main(String[] args) throws Exception {
        Path folder=Paths.get(args[0]);
        String ticket=new String(Files.readAllBytes(folder.resolve("ticket")),"UTF-8");
        try {
            new ObsTransfer(ticket.replace(".myhuaweicloud.com/",".myhuaweicloud.com.example/"));
            throw new AssertionError("Wrong endpoint accepted");
        } catch(IOException expected) {}
        List<String> puts=new ArrayList<>();
        ObsTransfer.Transport transport=new ObsTransfer.Transport() {
            public byte[] get(URL url) throws Exception {return Files.readAllBytes(folder.resolve("grant"));}
            public void report(String text) {}
            public void put(URL url,byte[] data) throws Exception {
                String name=url.getPath().substring(url.getPath().lastIndexOf('/')+1);
                puts.add(name);
                if(puts.size()==2) throw new EOFException();
                Files.write(folder.resolve(name),data);
            }
        };
        try(ObsTransfer sender=new ObsTransfer(ticket)) {
            sender.prepare(folder.toFile(),Files.newInputStream(folder.resolve("photo")),
                           Files.newInputStream(folder.resolve("video")));
            try {sender.send(transport);throw new AssertionError("Missed disconnect");}
            catch(EOFException expected) {}
            if(Files.exists(folder.resolve("ready"))) throw new AssertionError("Early commit");
            sender.send(transport);
            if(!puts.equals(Arrays.asList("0-0","0-1","0-1","1-0","ready")))
                throw new AssertionError("Bad retry order");
        }
    }
}

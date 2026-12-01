package kv;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;
import java.util.Set;
import java.util.Vector;
import site.ycsb.ByteIterator;
import site.ycsb.DB;
import site.ycsb.DBException;
import site.ycsb.Status;
import site.ycsb.StringByteIterator;

/**
 * YCSB binding for the sharded KV store: every YCSB operation is one HTTP call
 * to the coordinator's public API (api-spec.yaml).
 *
 * <p>Mapping: YCSB table = KV table (simple primary key, no sort key),
 * YCSB key = partition_key, YCSB fields = the JSON value.
 *
 * <ul>
 *   <li>insert / update -> POST /tables/{t}/records (upsert of the whole value; run
 *       workloads with writeallfields=true so an update carries every field)
 *   <li>read            -> POST /tables/{t}/records/read
 *   <li>delete          -> DELETE /tables/{t}/records
 *   <li>scan            -> not supported (no cross-partition range scan), so workload E is skipped
 * </ul>
 *
 * <p>Properties: kv.url (default http://127.0.0.1:8000), kv.timeout.ms (default 10000).
 */
public class ShardedKVClient extends DB {
  private static final ObjectMapper JSON = new ObjectMapper();
  // One HttpClient (connection pool) shared by all YCSB threads.
  private static volatile HttpClient http;
  private static final Set<String> CREATED_TABLES = java.util.concurrent.ConcurrentHashMap.newKeySet();

  private String base;
  private Duration timeout;

  @Override
  public void init() throws DBException {
    base = getProperties().getProperty("kv.url", "http://127.0.0.1:8000").replaceAll("/+$", "");
    timeout = Duration.ofMillis(Long.parseLong(getProperties().getProperty("kv.timeout.ms", "10000")));
    synchronized (ShardedKVClient.class) {
      if (http == null) {
        http = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5))
            .build();
      }
    }
  }

  private void ensureTable(String table) throws Exception {
    if (CREATED_TABLES.contains(table)) {
      return;
    }
    synchronized (CREATED_TABLES) {
      if (CREATED_TABLES.contains(table)) {
        return;
      }
      ObjectNode body = JSON.createObjectNode();
      body.put("table_name", table);
      body.put("partition_key_name", "ycsb_key");
      int code = send("POST", "/tables", body).statusCode();
      if (code != 201 && code != 409) {
        throw new DBException("cannot register table " + table + ": HTTP " + code);
      }
      CREATED_TABLES.add(table);
    }
  }

  private HttpResponse<String> send(String method, String path, JsonNode body) throws Exception {
    HttpRequest req = HttpRequest.newBuilder(URI.create(base + path))
        .timeout(timeout)
        .header("Content-Type", "application/json")
        .method(method, HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(body)))
        .build();
    return http.send(req, HttpResponse.BodyHandlers.ofString());
  }

  private static ObjectNode key(String key) {
    ObjectNode n = JSON.createObjectNode();
    n.put("partition_key", key);
    return n;
  }

  private static Status fromCode(int code) {
    if (code >= 200 && code < 300) {
      return Status.OK;
    }
    if (code == 404) {
      return Status.NOT_FOUND;
    }
    if (code == 503) {
      return Status.SERVICE_UNAVAILABLE;
    }
    return Status.ERROR;
  }

  private Status write(String table, String key, Map<String, ByteIterator> values) {
    try {
      ensureTable(table);
      ObjectNode body = key(key);
      ObjectNode value = body.putObject("value");
      for (Map.Entry<String, ByteIterator> e : values.entrySet()) {
        value.put(e.getKey(), e.getValue().toString());
      }
      return fromCode(send("POST", "/tables/" + table + "/records", body).statusCode());
    } catch (Exception e) {
      return Status.ERROR;
    }
  }

  @Override
  public Status insert(String table, String key, Map<String, ByteIterator> values) {
    return write(table, key, values);
  }

  @Override
  public Status update(String table, String key, Map<String, ByteIterator> values) {
    return write(table, key, values);
  }

  @Override
  public Status read(String table, String key, Set<String> fields, Map<String, ByteIterator> result) {
    try {
      ensureTable(table);
      HttpResponse<String> r = send("POST", "/tables/" + table + "/records/read", key(key));
      Status s = fromCode(r.statusCode());
      if (s != Status.OK) {
        return s;
      }
      JsonNode value = JSON.readTree(r.body()).path("value");
      for (Iterator<Map.Entry<String, JsonNode>> it = value.fields(); it.hasNext(); ) {
        Map.Entry<String, JsonNode> e = it.next();
        if (fields == null || fields.contains(e.getKey())) {
          result.put(e.getKey(), new StringByteIterator(e.getValue().asText()));
        }
      }
      return Status.OK;
    } catch (Exception e) {
      return Status.ERROR;
    }
  }

  @Override
  public Status delete(String table, String key) {
    try {
      ensureTable(table);
      return fromCode(send("DELETE", "/tables/" + table + "/records", key(key)).statusCode());
    } catch (Exception e) {
      return Status.ERROR;
    }
  }

  @Override
  public Status scan(String table, String startkey, int recordcount, Set<String> fields,
                     Vector<HashMap<String, ByteIterator>> result) {
    return Status.NOT_IMPLEMENTED;
  }
}

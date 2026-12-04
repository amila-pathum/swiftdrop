package com.stylecart.service;
import jakarta.annotation.PreDestroy;
import java.net.http.HttpClient;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.Callable;
import java.util.concurrent.CancellationException;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.UUID;
import java.math.BigDecimal;
import org.springframework.stereotype.Service;
import org.springframework.http.*;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.web.client.*;
import org.springframework.web.server.ResponseStatusException;
@Service
public class ShipmentService {
    private final SettingsService settings;private final BookingTransactions transactions;private final OrderService orders;
    private final RestClient http;
    private final RestClient trackingHttp;
    private final ThreadPoolExecutor trackingLookups = new ThreadPoolExecutor(
        8, 8, 30, TimeUnit.SECONDS, new ArrayBlockingQueue<>(100),
        Thread.ofVirtual().name("stylecart-tracking-", 0).factory());
    public ShipmentService(SettingsService settings,BookingTransactions transactions,OrderService orders){
        this.settings=settings;this.transactions=transactions;this.orders=orders;
        var factory=new JdkClientHttpRequestFactory(HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).followRedirects(HttpClient.Redirect.NEVER).build());
        factory.setReadTimeout(Duration.ofSeconds(18));http=RestClient.builder().requestFactory(factory).build();
        var trackingFactory = new JdkClientHttpRequestFactory(HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(2)).followRedirects(HttpClient.Redirect.NEVER).build());
        trackingFactory.setReadTimeout(Duration.ofSeconds(3));
        trackingHttp = RestClient.builder().requestFactory(trackingFactory).build();
    }

    public OrderService.OrderView withTracking(OrderService.OrderView order) {
        if (order.trackingNumber() == null) return order;
        try {
            return withTracking(order, settings.trackingGateway());
        } catch (ResponseStatusException exception) {
            return order;
        }
    }

    private OrderService.OrderView withTracking(OrderService.OrderView order, String gateway) {
        Tracking tracking;
        try {
            tracking = trackingHttp.get().uri(gateway + "/api/parcels/track/{number}",
                order.trackingNumber()).retrieve().body(Tracking.class);
        } catch (RestClientException exception) {
            return order;
        }
        if (tracking == null || !order.trackingNumber().equals(tracking.trackingNumber())
                || tracking.status() == null || !OrderService.STATUSES.contains(tracking.status())
                || tracking.trackingHistory() == null) return order;

        var history = new ArrayList<>(order.timeline());
        Instant latestWebhook = history.stream().map(OrderService.Timeline::occurredAt)
            .max(Comparator.naturalOrder()).orElse(Instant.MIN);
        Instant latestTracking = Instant.MIN;
        for (var entry : tracking.trackingHistory()) {
            if (entry == null || entry.timestamp() == null || entry.status() == null
                    || !OrderService.STATUSES.contains(entry.status())) continue;
            if (entry.status().equals(tracking.status()) && entry.timestamp().isAfter(latestTracking)) {
                latestTracking = entry.timestamp();
            }
            boolean alreadyRecorded = history.stream().anyMatch(event -> entry.status().equals(event.status())
                && entry.timestamp().toEpochMilli() == event.occurredAt().toEpochMilli());
            if (!alreadyRecorded) history.add(new OrderService.Timeline(null, entry.status(), entry.timestamp()));
        }
        history.sort(Comparator.comparing(OrderService.Timeline::occurredAt));
        String status = latestTracking.isAfter(latestWebhook) ? tracking.status() : order.deliveryStatus();
        return order.withTracking(status, List.copyOf(history));
    }

    public List<OrderService.OrderView> withTracking(List<OrderService.OrderView> orders) {
        var updated = new ArrayList<>(orders);
        var positions = new ArrayList<Integer>();
        for (int index = 0; index < orders.size(); index++) {
            var order = orders.get(index);
            if (order.trackingNumber() == null || "DELIVERED".equals(order.deliveryStatus())
                    || "CANCELLED".equals(order.deliveryStatus())) continue;
            positions.add(index);
        }
        if (positions.isEmpty()) return updated;

        // The timed batch can interrupt workers. Read settings before submitting HTTP-only jobs.
        String gateway;
        try {
            gateway = settings.trackingGateway();
        } catch (ResponseStatusException exception) {
            return updated;
        }
        List<Callable<OrderService.OrderView>> lookups = positions.stream()
            .<Callable<OrderService.OrderView>>map(index -> () -> withTracking(orders.get(index), gateway))
            .toList();
        try {
            var results = trackingLookups.invokeAll(lookups, 4, TimeUnit.SECONDS);
            for (int index = 0; index < results.size(); index++) {
                try {
                    updated.set(positions.get(index), results.get(index).get());
                } catch (CancellationException | ExecutionException exception) {
                    // The stored order remains available when a tracking lookup fails or times out.
                }
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
        } catch (RejectedExecutionException exception) {
            // Serve stored orders when tracking capacity is busy.
        }
        return updated;
    }

    @PreDestroy
    void stopTrackingLookups() {
        trackingLookups.shutdownNow();
    }

    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown=true)
    private record Tracking(String trackingNumber,String status,List<TrackingEntry> trackingHistory) {}
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown=true)
    private record TrackingEntry(String status,Instant timestamp) {}
    public OrderService.OrderView book(UUID id,boolean verifyDuplicate){
        var credentials=settings.credentials();if(credentials.apiKey()==null)throw new ResponseStatusException(HttpStatus.CONFLICT,"Save a SwiftDrop merchant API key in Integration first.");
        var job=transactions.prepare(id,verifyDuplicate);if(job.payload()==null)return orders.get(id,null);
        try{
            var response=http.post().uri(credentials.gateway()+"/api/merchants/integration/orders")
                .header("X-API-Key",credentials.apiKey()).contentType(MediaType.APPLICATION_JSON).body(job.payload()).retrieve().toEntity(Reply.class);
            var reply=response.getBody();
            if(!response.getStatusCode().is2xxSuccessful()||reply==null||!job.reference().equals(reply.merchantOrderReference())
                ||reply.trackingNumber()==null||reply.trackingNumber().isBlank()||reply.trackingNumber().length()>100||reply.status()==null||!OrderService.STATUSES.contains(reply.status()))throw new ResponseStatusException(HttpStatus.BAD_GATEWAY,"SwiftDrop did not return a valid shipment confirmation.");
            transactions.complete(id,reply);return orders.get(id,null);
        }catch(RestClientResponseException e){
            int status=e.getStatusCode().value();String message=switch(status){
                case 400->"SwiftDrop rejected the delivery details. Check the district and parcel details.";
                case 401->"SwiftDrop rejected the merchant API key. Check it in Integration.";
                case 403->"SwiftDrop requires an approved merchant and an active API key.";
                case 409->"SwiftDrop reports a reference conflict. Keep this original order reference.";
                default->"SwiftDrop is unavailable. Retry this same booking without creating a new order.";};
            transactions.failed(id,message);throw new ResponseStatusException(HttpStatusCode.valueOf(status==400||status==401||status==403||status==409?status:503),message);
        }catch(ResponseStatusException e){transactions.failed(id,e.getReason());throw e;}
        catch(RuntimeException e){String message="No reliable confirmation from SwiftDrop. Retry this original booking; its reference and request are preserved.";transactions.failed(id,message);throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,message);}
    }
    public void check(){var c=settings.credentials();if(c.apiKey()==null)throw new ResponseStatusException(HttpStatus.CONFLICT,"Configure an API key first.");
        try{var r=http.get().uri(c.gateway()+"/api/merchants/integration/orders?page=0&size=1").header("X-API-Key",c.apiKey()).retrieve().toBodilessEntity();
            if(!r.getStatusCode().is2xxSuccessful())throw new IllegalStateException();
        }catch(RuntimeException e){throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,"Connection check failed. Verify SwiftDrop is running, merchant approval and the API key.");}}
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown=true)
    public record Reply(String merchantOrderReference,String trackingNumber,String status,Parcel parcel){}
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown=true)
    public record Parcel(BigDecimal charge){}
}

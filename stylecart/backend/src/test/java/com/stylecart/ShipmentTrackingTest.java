package com.stylecart;

import com.stylecart.service.BookingTransactions;
import com.stylecart.service.OrderService;
import com.stylecart.service.SettingsService;
import com.stylecart.service.ShipmentService;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class ShipmentTrackingTest {
    @Test
    void fillsMissedStatusesWithoutDuplicatingWebhooksOrOverwritingNewerOnes() throws Exception {
        var gateway = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        gateway.createContext("/api/parcels/track/SD24527391", exchange -> {
            byte[] body = """
                {"trackingNumber":"SD24527391","status":"DELIVERED","trackingHistory":[
                  {"status":"IN_TRANSIT","timestamp":"2026-12-04T08:45:35Z"},
                  {"status":"OUT_FOR_DELIVERY","timestamp":"2026-12-04T08:46:00Z"},
                  {"status":"DELIVERED","timestamp":"2026-12-04T08:46:50Z"}
                ]}
                """.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, body.length);
            try (var out = exchange.getResponseBody()) { out.write(body); }
        });
        gateway.start();
        try {
            var settings = mock(SettingsService.class);
            Thread requestThread = Thread.currentThread();
            when(settings.trackingGateway()).thenAnswer(invocation -> {
                assertThat(Thread.currentThread()).isSameAs(requestThread);
                return "http://127.0.0.1:" + gateway.getAddress().getPort();
            });
            var shipments = new ShipmentService(settings, mock(BookingTransactions.class), mock(OrderService.class));
            var inTransit = event("IN_TRANSIT", "2026-12-04T08:45:35Z");
            var order = new OrderService.OrderView(UUID.randomUUID(), "SC-1", 1L, null, null, null,
                null, null, null, null, "BOOKED", "SD24527391", "IN_TRANSIT", null,
                Instant.parse("2026-12-04T08:43:00Z"), true, List.of(), List.of(inTransit));

            var updated = shipments.withTracking(order);
            assertThat(updated.deliveryStatus()).isEqualTo("DELIVERED");
            assertThat(updated.timeline()).extracting(OrderService.Timeline::status)
                .containsExactly("IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED");
            assertThat(updated.timeline().getFirst()).isEqualTo(inTransit);

            var newer = order.withTracking("CANCELLED", List.of(event("CANCELLED", "2026-12-04T08:47:00Z")));
            assertThat(shipments.withTracking(newer).deliveryStatus()).isEqualTo("CANCELLED");
            clearInvocations(settings);
            assertThat(shipments.withTracking(List.of(order, newer, order)))
                .extracting(OrderService.OrderView::deliveryStatus)
                .containsExactly("DELIVERED", "CANCELLED", "DELIVERED");
            verify(settings).trackingGateway();
        } finally {
            gateway.stop(0);
        }
    }

    private static OrderService.Timeline event(String status, String timestamp) {
        return new OrderService.Timeline(UUID.randomUUID(), status, Instant.parse(timestamp));
    }
}

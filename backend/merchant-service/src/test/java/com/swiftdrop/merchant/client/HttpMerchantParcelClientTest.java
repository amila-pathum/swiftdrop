package com.swiftdrop.merchant.client;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import java.io.IOException;
import java.time.Instant;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.*;
import static org.springframework.test.web.client.response.MockRestResponseCreators.*;

class HttpMerchantParcelClientTest {
    private static final String BASE_URL = "http://configured-parcel-service:8082";
    private static final String PATH = "/api/parcels/merchant?page=0&size=50";
    private final RestClient.Builder builder = RestClient.builder();
    private final MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
    private final ApplicationContextRunner contextRunner = new ApplicationContextRunner()
            .withBean(RestClient.Builder.class, () -> builder)
            .withBean(HttpMerchantParcelClient.class);

    @AfterEach
    void cleanUp() {
        SecurityContextHolder.clearContext();
        server.verify();
    }

    @Test
    void configuredUrlIsUsedAndPaginatedResponseIsParsed() {
        server.expect(requestTo(BASE_URL + PATH)).andExpect(method(HttpMethod.GET))
                .andRespond(withSuccess("""
                        {"content":[{"id":123,"trackingNumber":"SD-123","senderId":42,
                        "receiverName":"Receiver","receiverPhone":"0771234567",
                        "pickupAddress":"Pickup","deliveryAddress":"Delivery","status":"DELIVERED",
                        "merchantId":7,"merchantOrderReference":"ORDER-1","createdAt":"2026-11-01T10:00:00Z"}],
                        "totalElements":1,"number":0,"size":50}
                        """, MediaType.APPLICATION_JSON));
        contextRunner.withPropertyValues("PARCEL_SERVICE_URL=" + BASE_URL).run(context -> {
            assertThat(context.getBean(HttpMerchantParcelClient.class).getParcelsByMerchant(42L, 7L))
                    .containsExactly(new MerchantParcelDto("123", "SD-123", 42L, "Receiver", "0771234567",
                            "Pickup", "Delivery", "DELIVERED", "7", "ORDER-1",
                            Instant.parse("2026-11-01T10:00:00Z")));
        });
    }

    @Test
    void localUrlIsTheDefault() {
        server.expect(requestTo("http://localhost:8082" + PATH))
                .andRespond(withSuccess("{\"content\":[]}", MediaType.APPLICATION_JSON));
        contextRunner.run(context -> assertThat(context.getBean(HttpMerchantParcelClient.class)
                .getParcelsByMerchant(42L, 7L)).isEmpty());
    }

    @Test
    void emptyContentReturnsEmptyList() {
        server.expect(requestTo(BASE_URL + PATH))
                .andRespond(withSuccess("{\"content\":[]}", MediaType.APPLICATION_JSON));
        withClientReturningEmptyList();
    }

    @Test
    void httpFailureDoesNotRequestCustomerEndpoint() {
        // Only one request is allowed; a customer fallback fails this expectation.
        server.expect(requestTo(BASE_URL + PATH)).andRespond(withServerError());
        withClientReturningEmptyList();
    }

    @Test
    void unavailableServiceLogsWarningWithMerchantUserAndReturnsEmptyList() {
        Logger logger = (Logger) LoggerFactory.getLogger(HttpMerchantParcelClient.class);
        ListAppender<ILoggingEvent> appender = new ListAppender<>();
        appender.start();
        logger.addAppender(appender);
        try {
            server.expect(requestTo(BASE_URL + PATH))
                    .andRespond(withException(new IOException("Connection refused")));
            withClientReturningEmptyList();
            assertThat(appender.list).singleElement().satisfies(event -> {
                assertThat(event.getLevel()).isEqualTo(Level.WARN);
                assertThat(event.getFormattedMessage()).contains("merchant user 42", "Connection refused");
            });
        } finally {
            logger.detachAppender(appender);
            appender.stop();
        }
    }

    @Test
    void jwtBearerTokenIsForwarded() {
        Jwt jwt = Jwt.withTokenValue("merchant-jwt").header("alg", "RS256").subject("42").build();
        SecurityContextHolder.getContext().setAuthentication(new JwtAuthenticationToken(jwt));
        server.expect(requestTo(BASE_URL + PATH))
                .andExpect(header(HttpHeaders.AUTHORIZATION, "Bearer merchant-jwt"))
                .andRespond(withSuccess("{\"content\":[]}", MediaType.APPLICATION_JSON));
        withClientReturningEmptyList();
    }

    @Test
    void absentAuthenticationDoesNotAddBearerToken() {
        SecurityContextHolder.clearContext();
        server.expect(requestTo(BASE_URL + PATH)).andExpect(headerDoesNotExist(HttpHeaders.AUTHORIZATION))
                .andRespond(withSuccess("{\"content\":[]}", MediaType.APPLICATION_JSON));
        withClientReturningEmptyList();
    }

    private void withClientReturningEmptyList() {
        contextRunner.withPropertyValues("PARCEL_SERVICE_URL=" + BASE_URL).run(context ->
                assertThat(context.getBean(HttpMerchantParcelClient.class).getParcelsByMerchant(42L, 7L)).isEmpty());
    }
}

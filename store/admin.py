from django.contrib import admin
from .models import Product

@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'category', 'price', 'discount_price', 'stock', 'available')
    list_filter = ('category', 'available')
    search_fields = ('name', 'description')
    list_editable = ('price', 'stock', 'available')

from .models import Order, OrderItem

class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ('product_name', 'price', 'quantity')

@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('id', 'customer_name', 'phone', 'total_amount', 'status', 'created_at')
    list_filter = ('status', 'created_at')
    search_fields = ('customer_name', 'phone')
    list_editable = ('status',)
    inlines = [OrderItemInline]

from .models import ProductVariant

class ProductVariantInline(admin.TabularInline):
    model = ProductVariant
    extra = 1

ProductAdmin.inlines = [ProductVariantInline]

from .models import Review

@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ('customer_name', 'product', 'rating', 'is_approved', 'created_at')
    list_filter = ('rating', 'is_approved', 'created_at')
    search_fields = ('customer_name', 'title', 'comment', 'product__name')
    list_editable = ('is_approved',)
    readonly_fields = ('created_at',)


<template>
  <div>
    <h2>주문 이력</h2>
    <table>
      <tr v-for="h in histories" :key="h.seq"><td>{{ h.status }}</td><td>{{ h.chgDt }}</td></tr>
    </table>
  </div>
</template>

<script>
import axios from 'axios';

export default {
  name: 'OrderHistory',
  data() {
    return { histories: [] };
  },
  methods: {
    async fetchHistory(orderNo) {
      const res = await axios.get(`/api/v2/orders/${orderNo}/history`);
      this.histories = res.data;
    },
  },
};
</script>
